"""The rclone tests use a real rclone when there is one, on PATH or in RCLONE."""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

import pytest

from uppercut_sqlite_backup_set import Backup, BackupError, CopyResult, copy_backups

from .conftest import files_in, make_backup

RCLONE: Final[str | None] = os.environ.get("RCLONE") or shutil.which("rclone")
NOW: Final[datetime] = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)

destinations: pytest.MarkDecorator = pytest.mark.parametrize(
    "kind",
    [
        "folder",
        # `:local` is a remote with every hash. `chunker` over it is one that gives no hash at all.
        pytest.param("remote", marks=pytest.mark.skipif(RCLONE is None, reason="no rclone")),
        pytest.param("remote without hashes", marks=pytest.mark.skipif(RCLONE is None, reason="no rclone")),
    ],
)


def destination_of(kind: str, folder: Path) -> str:
    if kind == "folder":
        return str(folder)
    if kind == "remote":
        return f":local:{folder}"
    return f":chunker,hash_type=none,remote='{folder}':"


@destinations
def test_copies_what_is_missing_and_only_that(tmp_path: Path, kind: str) -> None:
    there: Path = tmp_path / "there" / "app"
    old: Backup = make_backup(tmp_path / "here", NOW - timedelta(days=1))
    destination: str = destination_of(kind, there)
    assert copy_backups(tmp_path / "here", destination, rclone=RCLONE) == CopyResult(copied=(old,), present=())
    new: Backup = make_backup(tmp_path / "here", NOW)
    assert copy_backups(tmp_path / "here", destination, rclone=RCLONE) == CopyResult(copied=(new,), present=(old,))
    assert files_in(there) == files_in(tmp_path / "here")
    assert (there / new.path.name).read_bytes() == new.path.read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no permission bits")
def test_a_copy_in_a_second_folder_is_as_private_as_the_backup(tmp_path: Path) -> None:
    backup: Backup = make_backup(tmp_path / "here", NOW)
    backup.path.chmod(0o600)
    copy_backups(tmp_path / "here", tmp_path / "there")
    assert (tmp_path / "there" / backup.path.name).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("damaged", ["backup", "checksum"])
@destinations
def test_a_damaged_copy_of_the_same_size_and_time_is_found_and_replaced(
    tmp_path: Path, kind: str, damaged: str
) -> None:
    there: Path = tmp_path / "there"
    backup: Backup = make_backup(tmp_path / "here", NOW)
    destination: str = destination_of(kind, there)
    copy_backups(tmp_path / "here", destination, rclone=RCLONE)
    copy: Path = there / (backup.path if damaged == "backup" else backup.checksum_path).name
    good: bytes = copy.read_bytes()
    times: os.stat_result = copy.stat()
    copy.write_bytes(b"?" + good[1:])
    os.utime(copy, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert copy_backups(tmp_path / "here", destination, rclone=RCLONE).copied == (backup,)
    assert copy.read_bytes() == good


@destinations
def test_a_damaged_backup_never_replaces_a_good_copy(tmp_path: Path, kind: str) -> None:
    there: Path = tmp_path / "there"
    damaged: Backup = make_backup(tmp_path / "here", NOW)
    destination: str = destination_of(kind, there)
    copy_backups(tmp_path / "here", destination, rclone=RCLONE)
    good: bytes = (there / damaged.path.name).read_bytes()
    damaged.path.write_bytes(b"?")
    other: Backup = make_backup(tmp_path / "here", NOW - timedelta(days=1))
    with pytest.raises(BackupError, match="does not match its checksum"):
        copy_backups(tmp_path / "here", destination, rclone=RCLONE)
    assert (there / damaged.path.name).read_bytes() == good
    assert (there / other.path.name).exists(), "one damaged backup stopped the others"


@pytest.mark.skipif(RCLONE is None, reason="no rclone")
def test_a_remote_that_fails_is_an_error(tmp_path: Path) -> None:
    make_backup(tmp_path / "here", NOW)
    with pytest.raises(BackupError, match="rclone lsjson failed"):
        copy_backups(tmp_path / "here", "no-such-remote-is-configured:app", rclone=RCLONE)


def test_nothing_to_copy_and_no_rclone_are_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(BackupError, match="has no backups"):
        copy_backups(tmp_path, tmp_path / "there")
    make_backup(tmp_path / "here", NOW)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(BackupError, match="needs rclone"):
        copy_backups(tmp_path / "here", "drive:app")
