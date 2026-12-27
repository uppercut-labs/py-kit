"""A second copy of every backup, in another folder or on an rclone remote."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Protocol

from uppercut_sqlite_backup_set.backups import (
    CHUNK_BYTES,
    Backup,
    BackupError,
    HashName,
    flush_to_disk,
    hash_file,
    list_backups,
    make_private,
    partial_file,
    verify_checksum,
)

# A drive letter such as D:\backups is a folder, and rclone remote names have two characters or more here.
RCLONE_REMOTE: Final[re.Pattern[str]] = re.compile(r":?[A-Za-z0-9_][A-Za-z0-9_. +@-]+(,[^:]*)?:.*", re.DOTALL)
SHARED_HASHES: Final[tuple[HashName, ...]] = ("sha256", "sha1", "md5")


@dataclass(frozen=True)
class CopyResult:
    """What `copy_backups` did: `copied` were missing or damaged there, `present` were already good."""

    copied: tuple[Backup, ...]
    present: tuple[Backup, ...]


class _SecondPlace(Protocol):
    def has(self, backup: Backup, digest: str) -> bool:
        """Whether the backup is there with this SHA-256, by reading or hashing what is there."""

    def put(self, backup: Backup) -> None: ...


class _Folder:
    def __init__(self, folder: Path) -> None:
        self._folder: Path = folder

    def has(self, backup: Backup, digest: str) -> bool:
        there: Path = self._folder / backup.path.name
        return there.is_file() and hash_file(there) == digest and self._has_checksum(backup)

    def _has_checksum(self, backup: Backup) -> bool:
        there: Path = self._folder / backup.checksum_path.name
        return there.is_file() and there.read_bytes() == backup.checksum_path.read_bytes()

    def put(self, backup: Backup) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        for source in (backup.checksum_path, backup.path):
            with partial_file(self._folder / source.name) as partial:
                make_private(partial)
                shutil.copyfile(source, partial)
                flush_to_disk(partial)
                # A drive that keeps no modes, such as exFAT, can refuse. The copy then stays its owner's alone.
                with suppress(PermissionError):
                    shutil.copymode(source, partial)
                partial.replace(self._folder / source.name)


class _RcloneRemote:
    def __init__(self, remote: str, rclone: str) -> None:
        self._remote: str = remote if remote.endswith((":", "/")) else remote + "/"
        self._rclone: str = rclone
        self._listing: Mapping[str, Mapping[str, str]] | None = None

    def _run(self, *arguments: str, missing_is_empty: bool = False) -> str:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [self._rclone, *arguments], capture_output=True, text=True, encoding="utf-8", check=False
        )
        # rclone's exit code 3 is "directory not found".
        if done.returncode == 3 and missing_is_empty:
            return "[]"
        if done.returncode != 0:
            raise BackupError(f"rclone {arguments[0]} failed ({done.returncode}): {done.stderr.strip()[-300:]}")
        return done.stdout

    def _files(self) -> Mapping[str, Mapping[str, str]]:
        """The hashes that the remote gives for each file, by file name."""
        if self._listing is None:
            text: str = self._run("lsjson", "--files-only", "--hash", self._remote, missing_is_empty=True)
            entries: object = json.loads(text)
            listing: dict[str, dict[str, str]] = {}
            for entry in entries if isinstance(entries, list) else []:
                if not isinstance(entry, dict):
                    raise BackupError("rclone lsjson gave an answer this package does not understand")
                hashes: object = entry.get("Hashes")
                listing[str(entry.get("Name"))] = (
                    {str(kind).lower(): str(value) for kind, value in hashes.items() if value}
                    if isinstance(hashes, dict)
                    else {}
                )
            self._listing = listing
        return self._listing

    def has(self, backup: Backup, digest: str) -> bool:
        checksum: Path = backup.checksum_path
        return self._has_file(checksum, hash_file(checksum)) and self._has_file(backup.path, digest)

    def _has_file(self, file: Path, digest: str) -> bool:
        """Whether the remote has this file with the same content. `digest` is its SHA-256."""
        hashes: Mapping[str, str] | None = self._files().get(file.name)
        if hashes is None:
            return False
        for kind in SHARED_HASHES:
            if kind in hashes:
                return hashes[kind] == (digest if kind == "sha256" else hash_file(file, kind))
        return self._read_back(file.name) == digest

    def _read_back(self, file_name: str) -> str:
        """For a remote that has no hash of its own: read the whole file again."""
        digest: hashlib._Hash = hashlib.sha256()
        with subprocess.Popen([self._rclone, "cat", self._remote + file_name], stdout=subprocess.PIPE) as process:
            output: IO[bytes] | None = process.stdout
            while output is not None and (chunk := output.read(CHUNK_BYTES)):
                digest.update(chunk)
        if process.returncode != 0:
            raise BackupError(f"rclone cat failed ({process.returncode}) for {file_name}")
        return digest.hexdigest()

    def put(self, backup: Backup) -> None:
        for source in (backup.checksum_path, backup.path):
            # Without --ignore-times rclone can skip a damaged file that has the same size and time.
            self._run("copyto", "--ignore-times", str(source), self._remote + source.name)
        self._listing = None


def _second_place(destination: str | Path, rclone: str | None) -> _SecondPlace:
    if isinstance(destination, Path) or RCLONE_REMOTE.fullmatch(destination) is None:
        return _Folder(Path(destination))
    program: str | None = rclone or shutil.which("rclone")
    if program is None:
        raise BackupError(f"{destination} needs rclone, which was not found")
    return _RcloneRemote(destination, program)


def copy_backups(
    folder: Path, destination: str | Path, *, name: str | None = None, rclone: str | None = None
) -> CopyResult:
    """Copy every backup that the second place does not have yet, and check each one there.

    `destination` is a folder, or an rclone remote such as `drive:backups/app`. Each backup is checked against its
    own checksum first, so a damaged one never replaces a good copy. Raises BackupError that names every failure,
    after trying the rest. Nothing is ever deleted at the second place.
    """
    found: tuple[Backup, ...] = list_backups(folder, name) if folder.is_dir() else ()
    if not found:
        raise BackupError(f"{folder} has no backups" + (f" of {name}" if name else ""))
    place: _SecondPlace = _second_place(destination, rclone)
    copied: list[Backup] = []
    present: list[Backup] = []
    problems: list[str] = []
    for backup in found:
        try:
            digest: str = verify_checksum(backup)
            if place.has(backup, digest):
                present.append(backup)
                continue
            place.put(backup)
            if not place.has(backup, digest):
                raise BackupError(f"{backup.path.name} does not match its checksum at {destination}")
            copied.append(backup)
        except (BackupError, OSError) as error:
            problems.append(str(error))
    if problems:
        raise BackupError("; ".join(problems))
    return CopyResult(copied=tuple(copied), present=tuple(present))
