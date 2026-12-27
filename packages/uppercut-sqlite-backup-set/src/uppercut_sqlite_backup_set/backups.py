"""One backup: how it is named, taken, checked and restored."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from typing_extensions import TypeAlias

FILE_NAME: Final[re.Pattern[str]] = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)-(?P<taken>\d{8}T\d{6}Z)\.db")
SAFE_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
STAMP: Final[str] = "%Y%m%dT%H%M%SZ"
SIDE_FILES: Final[tuple[str, ...]] = ("-wal", "-shm", "-journal")
STALE_AFTER_SECONDS: Final[int] = 24 * 60 * 60
CHUNK_BYTES: Final[int] = 1 << 20
HashName: TypeAlias = Literal["sha256", "sha1", "md5"]
HASHES: Final[Mapping[HashName, Callable[[], hashlib._Hash]]] = {
    "sha256": hashlib.sha256,
    "sha1": hashlib.sha1,
    "md5": hashlib.md5,
}
SQLITE_BUSY: Final[int] = 5
SQLITE_LOCKED: Final[int] = 6


class BackupError(Exception):
    """A backup could not be taken, checked, copied or restored. Nothing half done was left in place."""


@dataclass(frozen=True)
class Backup:
    """One backup file. `NAME-20261226T031500Z.db` has its SHA-256 beside it in `NAME-20261226T031500Z.db.sha256`."""

    path: Path
    name: str
    taken_at: datetime

    @property
    def checksum_path(self) -> Path:
        return self.path.with_name(self.path.name + ".sha256")


def hash_file(path: Path, algorithm: HashName = "sha256") -> str:
    digest: hashlib._Hash = HASHES[algorithm]()
    with path.open("rb") as source:
        while chunk := source.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def flush_to_disk(path: Path) -> None:
    with path.open("r+b") as file:
        os.fsync(file.fileno())


def _backup_at(path: Path) -> Backup | None:
    """What the file's name says, or None for a file that does not have a backup's name."""
    match: re.Match[str] | None = FILE_NAME.fullmatch(path.name)
    if match is None:
        return None
    taken_at: datetime = datetime.strptime(match["taken"], STAMP).replace(tzinfo=timezone.utc)
    return Backup(path=path, name=match["name"], taken_at=taken_at)


def list_backups(folder: Path, name: str | None = None) -> tuple[Backup, ...]:
    """The backups in a folder, newest first. Other files are not looked at."""
    found: list[Backup] = []
    for path in folder.iterdir():
        backup: Backup | None = _backup_at(path)
        if backup is not None and name in (None, backup.name) and path.is_file():
            found.append(backup)
    return tuple(sorted(found, key=lambda each: (each.taken_at, each.name), reverse=True))


def _open_read_only(path: Path, *, never_changes: bool) -> sqlite3.Connection:
    # as_uri escapes the characters that would end the path, such as ? and #.
    query: str = "?mode=ro&immutable=1" if never_changes else "?mode=ro"
    return sqlite3.connect(path.resolve().as_uri() + query, uri=True, timeout=1)


def _check_content(connection: sqlite3.Connection, label: str) -> None:
    problems: list[tuple[str]] = connection.execute("PRAGMA integrity_check").fetchall()
    if problems != [("ok",)]:
        raise BackupError(f"{label} fails SQLite's integrity check: {problems[0][0] if problems else 'no answer'}")
    if connection.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,):
        raise BackupError(f"{label} is empty: it has no tables")


def _copy_live(source: sqlite3.Connection, target: sqlite3.Connection, wait_seconds: float) -> None:
    """SQLite's own online copy. One step for the whole file, so a busy writer cannot make it start over for ever."""
    deadline: float = time.monotonic() + wait_seconds

    def stop_waiting(status: int, _remaining: int, _total: int) -> None:
        if status in (SQLITE_BUSY, SQLITE_LOCKED) and time.monotonic() > deadline:
            raise BackupError(f"the database stayed locked for {wait_seconds:g} seconds")

    source.backup(target, pages=-1, progress=stop_waiting, sleep=0.1)


def _copy_and_check(database: Path, copy: Path, wait_seconds: float) -> None:
    try:
        with (
            closing(_open_read_only(database, never_changes=False)) as source,
            closing(sqlite3.connect(copy)) as target,
        ):
            _copy_live(source, target, wait_seconds)
            # A copy of a database in WAL mode is in WAL mode too, and would grow side files when it is opened.
            target.execute("PRAGMA journal_mode = DELETE").fetchone()
            _check_content(target, f"the copy of {database}")
    except sqlite3.Error as error:
        raise BackupError(f"{database} could not be copied: {error}") from error


@contextmanager
def partial_file(final: Path) -> Iterator[Path]:
    """A temporary file beside `final`. It and its side files are gone afterwards, unless it was renamed."""
    partial: Path = final.with_name(f".{final.name}.{uuid.uuid4().hex}.partial")
    try:
        yield partial
    finally:
        for suffix in ("", *SIDE_FILES):
            partial.with_name(partial.name + suffix).unlink(missing_ok=True)


def make_private(partial: Path) -> None:
    """Make the empty file that a copy is written into, for its owner alone until it gets the mode it is to have."""
    partial.touch(mode=0o600, exist_ok=False)


def _remove_stale_partials(folder: Path) -> None:
    """What a killed run left behind. A run that is still going is younger than a day."""
    for path in folder.glob(".*.partial*"):
        try:
            if time.time() - path.stat().st_mtime > STALE_AFTER_SECONDS:
                path.unlink()
        except FileNotFoundError:
            continue


def _reserve(folder: Path, name: str) -> Backup:
    """The next backup of this name. Its checksum file is made now, so two runs in one second do not share a name."""
    while True:
        moment: datetime = datetime.now(timezone.utc).replace(microsecond=0)
        backup: Backup = Backup(path=folder / f"{name}-{moment.strftime(STAMP)}.db", name=name, taken_at=moment)
        try:
            if not backup.path.exists():
                backup.checksum_path.touch(exist_ok=False)
                return backup
        except FileExistsError:
            pass
        time.sleep(0.1)


def take(database: Path, folder: Path, *, name: str | None = None, wait_seconds: float = 60) -> Backup:
    """Copy a database that may be in use, check the copy, and put it in `folder` with its checksum.

    `name` is the file's name without its ending unless given. The backup file appears last and in one step, so a
    file with a backup's name is always complete. Raises BackupError and leaves nothing behind when the database is
    missing, empty, damaged, or locked for longer than `wait_seconds`.
    """
    label: str = name if name is not None else database.stem
    if SAFE_NAME.fullmatch(label) is None:
        raise BackupError(f"{label!r} cannot be a backup's name: use letters, digits, dots, dashes and underscores")
    if not database.is_file():
        raise BackupError(f"{database} does not exist")
    folder.mkdir(parents=True, exist_ok=True)
    _remove_stale_partials(folder)
    backup: Backup = _reserve(folder, label)
    try:
        with partial_file(backup.path) as partial:
            make_private(partial)
            _copy_and_check(database, partial, wait_seconds)
            flush_to_disk(partial)
            shutil.copymode(database, partial)
            write_checksum(backup.checksum_path, hash_file(partial), backup.path.name)
            partial.rename(backup.path)
    finally:
        if not backup.path.exists():
            backup.checksum_path.unlink(missing_ok=True)
    return backup


def write_checksum(path: Path, digest: str, file_name: str) -> None:
    """In the format of `shasum -a 256`, so `shasum -c` can check it without this package."""
    with partial_file(path) as partial:
        # Bytes, because shasum takes a carriage return for a part of the name.
        partial.write_bytes(f"{digest}  {file_name}\n".encode())
        flush_to_disk(partial)
        partial.replace(path)


def read_checksum(backup: Backup) -> str:
    try:
        words: list[str] = backup.checksum_path.read_text(encoding="utf-8").split()
    except FileNotFoundError:
        raise BackupError(f"{backup.path.name} has no checksum file") from None
    if len(words) != 2 or re.fullmatch(r"[0-9a-f]{64}", words[0]) is None or words[1] != backup.path.name:
        raise BackupError(f"{backup.checksum_path.name} is not a checksum of {backup.path.name}")
    return words[0]


def verify_checksum(backup: Backup) -> str:
    """The backup's SHA-256, once the file is known to match it."""
    digest: str = read_checksum(backup)
    if hash_file(backup.path) != digest:
        raise BackupError(f"{backup.path.name} does not match its checksum")
    return digest


def verify(backup: Backup) -> None:
    """Raise BackupError unless the file matches its checksum and SQLite finds nothing wrong in it."""
    verify_checksum(backup)
    try:
        with closing(_open_read_only(backup.path, never_changes=True)) as connection:
            _check_content(connection, backup.path.name)
            # SQLite leaves CHECK constraints out when it cannot write, so a copy that ends with its connection is
            # checked too. SQLite keeps it in memory, and in its own temporary file when it is large.
            has_check: tuple[object, ...] | None = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND sql LIKE '%check%'"
            ).fetchone()
            if has_check is not None:
                with closing(sqlite3.connect("")) as scratch:
                    connection.backup(scratch)
                    _check_content(scratch, backup.path.name)
    except sqlite3.Error as error:
        raise BackupError(f"{backup.path.name} cannot be read: {error}") from error


def verify_folder(folder: Path, *, name: str | None = None, max_age: timedelta | None = None) -> tuple[Backup, ...]:
    """Verify every backup in a folder and return them, newest first.

    Raises BackupError that names every bad one. A folder with no backups is an error too, and so is a newest
    backup, of any name in the folder, that is older than `max_age`.
    """
    found: tuple[Backup, ...] = list_backups(folder, name) if folder.is_dir() else ()
    if not found:
        raise BackupError(f"{folder} has no backups" + (f" of {name}" if name else ""))
    problems: list[str] = []
    for backup in found:
        try:
            verify(backup)
        except BackupError as error:
            problems.append(str(error))
    if max_age is not None:
        newest: dict[str, Backup] = {backup.name: backup for backup in reversed(found)}
        for backup in newest.values():
            if datetime.now(timezone.utc) - backup.taken_at > max_age:
                problems.append(f"the newest backup of {backup.name} is from {backup.taken_at:%Y-%m-%d %H:%M} UTC")
    if problems:
        raise BackupError("; ".join(problems))
    return found


def _set_aside(database: Path) -> Path | None:
    """Rename a database and its side files together, so the old one can still be opened under its new name."""
    aside: Path = database
    while aside == database or aside.exists():
        aside = database.with_name(
            f"{database.name}.replaced-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        )
    is_moved: bool = False
    # The database goes first: if this stops half way it is missing, which is seen, and not open without its newest
    # changes, which is not.
    for suffix in ("", *SIDE_FILES):
        path: Path = database.with_name(database.name + suffix)
        if path.exists():
            path.rename(aside.with_name(aside.name + suffix))
            is_moved = True
    return aside if is_moved else None


def restore(backup_file: Path, database: Path, *, replace: bool = False) -> Path | None:
    """Verify a backup and put a copy of it in place as `database`. Stop the program that uses it first.

    An existing database is refused unless `replace` is given. Then it is renamed, never deleted, together with its
    `-wal`, `-shm` and `-journal` files, which SQLite would otherwise apply to the restored one. Returns the renamed
    file, or None when there was nothing to rename.
    """
    backup: Backup | None = _backup_at(backup_file)
    if backup is None or not backup_file.is_file():
        raise BackupError(f"{backup_file} is not a backup of this package")
    verify(backup)
    in_the_way: list[str] = [
        database.name + suffix for suffix in ("", *SIDE_FILES) if database.with_name(database.name + suffix).exists()
    ]
    if in_the_way and not replace:
        raise BackupError(f"{database.parent} already has {', '.join(in_the_way)}; nothing was restored")
    database.parent.mkdir(parents=True, exist_ok=True)
    with partial_file(database) as partial:
        make_private(partial)
        shutil.copyfile(backup.path, partial)
        flush_to_disk(partial)
        if hash_file(partial) != read_checksum(backup):
            raise BackupError(f"the copy of {backup.path.name} does not match its checksum; nothing was restored")
        shutil.copymode(backup.path, partial)
        aside: Path | None = _set_aside(database)
        partial.rename(database)
    return aside
