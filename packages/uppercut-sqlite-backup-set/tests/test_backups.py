from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

import pytest

from uppercut_sqlite_backup_set import Backup, BackupError, backups, list_backups, restore, take, verify, verify_folder
from uppercut_sqlite_backup_set.backups import hash_file, write_checksum

from .conftest import damage_quietly, files_in, log_length, make_database

# Windows has no question mark in a file name.
QUESTION: Final[str] = "" if os.name == "nt" else "?"


@pytest.mark.parametrize("journal_mode", ["wal", "delete"])
def test_copies_taken_under_write_load_are_whole(
    tmp_path: Path, journal_mode: str, start_writer: Callable[[Path], None]
) -> None:
    database: Path = make_database(tmp_path / "app.db", journal_mode)
    start_writer(database)
    lengths: list[int] = []
    for _ in range(4):
        lengths.append(log_length(take(database, tmp_path / "backups").path))
        time.sleep(0.2)
    assert lengths == sorted(lengths)
    assert lengths[-1] > lengths[0], "the writer was not writing, so this test showed nothing"
    assert len(verify_folder(tmp_path / "backups")) == 4


def test_a_backup_is_one_file_with_a_checksum_that_other_tools_can_check(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", "wal")
    backup: Backup = take(database, tmp_path / "backups")
    assert files_in(tmp_path / "backups") == {backup.path.name, backup.checksum_path.name}
    verify(backup)
    assert files_in(tmp_path / "backups") == {backup.path.name, backup.checksum_path.name}
    tool: str | None = shutil.which("sha256sum") or shutil.which("shasum")
    assert tool is not None
    subprocess.run([tool, "-c", backup.checksum_path.name], cwd=tmp_path / "backups", check=True)


def test_changes_that_are_still_in_the_wal_file_are_in_the_backup(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", "wal", rows=3)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA wal_autocheckpoint = 0")
        connection.execute("INSERT INTO log(amount) VALUES (0)")
        connection.execute("UPDATE account SET moves = moves + 1")
        connection.commit()
        assert database.with_name("app.db-wal").stat().st_size > 0
        assert log_length(take(database, tmp_path / "backups").path) == 4


def test_a_path_with_characters_that_mean_something_in_a_uri(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / f"odd {QUESTION}mode=rwc#100%25 name" / "app.db")
    assert log_length(take(database, tmp_path / f"back {QUESTION}ups#").path) == 200


@pytest.mark.skipif(os.name == "nt", reason="Windows takes the permissions from the folder")
def test_the_copy_is_as_private_as_the_database(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db")
    database.chmod(0o600)
    assert take(database, tmp_path / "backups").path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="Windows has no permission bits")
def test_nobody_else_can_read_a_copy_while_it_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database: Path = make_database(tmp_path / "app.db")
    database.chmod(0o600)
    seen: list[int] = []

    def flush_and_look(path: Path) -> None:
        # The mode is put right after this, so what stands here is what the file had while it was filled.
        if ".db." in path.name and ".sha256" not in path.name:
            seen.append(path.stat().st_mode & 0o777)

    monkeypatch.setattr(backups, "flush_to_disk", flush_and_look)
    before: int = os.umask(0o022)
    try:
        backup: Backup = take(database, tmp_path / "backups")
        backup.path.chmod(0o644)
        restore(backup.path, tmp_path / "restored.db")
    finally:
        os.umask(before)
    assert seen == [0o600, 0o600]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="root can write to a read-only file")
def test_a_read_only_database_is_backed_up_and_restored(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", "delete")
    database.chmod(0o444)
    backup: Backup = take(database, tmp_path / "backups")
    restore(backup.path, tmp_path / "restored.db")
    assert (tmp_path / "restored.db").stat().st_mode & 0o777 == 0o444


def test_two_backups_in_the_same_second_do_not_replace_each_other(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", rows=3)
    with ThreadPoolExecutor(max_workers=3) as pool:
        taken: list[Backup] = list(pool.map(lambda _: take(database, tmp_path / "backups"), range(3)))
    assert len({backup.path for backup in taken}) == 3
    assert len(verify_folder(tmp_path / "backups")) == 3


def test_what_cannot_be_backed_up_is_an_error_and_leaves_nothing(tmp_path: Path) -> None:
    folder: Path = tmp_path / "backups"
    with pytest.raises(BackupError, match="does not exist"):
        take(tmp_path / "missing.db", folder)
    assert not (tmp_path / "missing.db").exists()
    (tmp_path / "empty.db").touch()
    with pytest.raises(BackupError, match="has no tables"):
        take(tmp_path / "empty.db", folder)
    (tmp_path / "text.db").write_text("not a database, but long enough to look at" * 100, encoding="utf-8")
    with pytest.raises(BackupError, match="could not be copied"):
        take(tmp_path / "text.db", folder)
    damaged: Path = make_database(tmp_path / "damaged.db", "delete")
    with damaged.open("r+b") as file:
        file.seek(20 * 4096)
        file.write(os.urandom(4096 * 5))
    with pytest.raises(BackupError, match="could not be copied: database disk image is malformed"):
        take(damaged, folder)
    quiet: Path = make_database(tmp_path / "quiet.db")
    damage_quietly(quiet)
    with pytest.raises(BackupError, match="fails SQLite's integrity check: NULL value in quiet.value"):
        take(quiet, folder)
    with pytest.raises(BackupError, match="cannot be a backup's name"):
        take(damaged, folder, name="../up")
    assert files_in(folder) == set()


def test_a_database_that_stays_locked_is_an_error_and_not_a_wait_for_ever(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", "delete")
    with closing(sqlite3.connect(database, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(BackupError, match="locked"):
            take(database, tmp_path / "backups", wait_seconds=0.3)
        other.execute("ROLLBACK")
    assert files_in(tmp_path / "backups") == set()
    assert log_length(take(database, tmp_path / "backups").path) == 200


def test_a_stopped_run_leaves_no_file_that_looks_like_a_backup(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", "delete")
    folder: Path = tmp_path / "backups"
    with closing(sqlite3.connect(database, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        for stop in ("terminate", "kill"):
            process: subprocess.Popen[bytes] = subprocess.Popen(
                [sys.executable, "-m", "uppercut_sqlite_backup_set", "take", str(database), str(folder)],
                env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
            )
            deadline: float = time.monotonic() + 20
            while not (folder.exists() and any(name.endswith(".partial") for name in files_in(folder))):
                assert time.monotonic() < deadline
                time.sleep(0.02)
            getattr(process, stop)()
            process.wait(timeout=20)
            assert list_backups(folder) == ()
            # Windows has no soft signal: there both end the process on the spot.
            if stop == "terminate" and os.name != "nt":
                assert files_in(folder) == set()
        other.execute("ROLLBACK")
    left: list[Path] = [path for path in folder.iterdir() if ".partial" in path.name]
    assert left, "the killed run left nothing, so the clean-up below shows nothing"
    take(database, folder)
    assert all(path.exists() for path in left), "a run that may still be going was disturbed"
    yesterday: float = time.time() - 25 * 60 * 60
    for path in left:
        os.utime(path, (yesterday, yesterday))
    take(database, folder)
    assert not any(path.exists() for path in left)


def test_verify_finds_damage_a_missing_checksum_and_an_empty_folder(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db")
    folder: Path = tmp_path / "backups"
    with pytest.raises(BackupError, match="has no backups"):
        verify_folder(folder)
    good, flipped, short, bare = (take(database, folder, name=name) for name in ("good", "flipped", "short", "bare"))
    with flipped.path.open("r+b") as file:
        file.seek(9000)
        file.write(b"\x00\xff")
    os.truncate(short.path, short.path.stat().st_size - 4096)
    bare.checksum_path.unlink()
    with pytest.raises(BackupError) as caught:
        verify_folder(folder)
    assert "flipped" in str(caught.value) and "short" in str(caught.value) and "bare" in str(caught.value)
    assert good.path.name not in str(caught.value)
    assert verify_folder(folder, name="good") == (good,)
    with pytest.raises(BackupError, match="has no backups of other"):
        verify_folder(folder, name="other")


def test_a_right_checksum_of_a_damaged_database_does_not_pass(tmp_path: Path) -> None:
    backup: Backup = take(make_database(tmp_path / "app.db"), tmp_path / "backups")
    damage_quietly(backup.path)
    write_checksum(backup.checksum_path, hash_file(backup.path), backup.path.name)
    with pytest.raises(BackupError, match="integrity check"):
        verify(backup)


def test_verify_finds_a_row_that_breaks_a_check_constraint(tmp_path: Path) -> None:
    """The file is whole and its checksum right. A connection that cannot write does not look at these constraints."""
    backup: Backup = take(make_database(tmp_path / "app.db"), tmp_path / "backups")
    with closing(sqlite3.connect(backup.path)) as database:
        database.execute("CREATE TABLE prices (cents INTEGER CHECK (cents >= 0))")
        database.execute("INSERT INTO prices VALUES (5)")
        database.commit()
    write_checksum(backup.checksum_path, hash_file(backup.path), backup.path.name)
    verify(backup)
    with closing(sqlite3.connect(backup.path)) as database:
        database.execute("PRAGMA ignore_check_constraints = ON")
        database.execute("INSERT INTO prices VALUES (-5)")
        database.commit()
    write_checksum(backup.checksum_path, hash_file(backup.path), backup.path.name)
    with pytest.raises(BackupError, match="CHECK constraint failed in prices"):
        verify(backup)


def test_verify_says_when_the_newest_backup_of_any_name_is_too_old(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db")
    folder: Path = tmp_path / "backups"
    take(database, folder, name="fresh")
    recent: Backup = take(database, folder, name="stopped")
    old_name: str = f"stopped-{datetime.now(timezone.utc) - timedelta(hours=30):%Y%m%dT%H%M%SZ}.db"
    checksum: str = recent.checksum_path.read_text(encoding="utf-8").replace(recent.path.name, old_name)
    recent.path.rename(folder / old_name)
    recent.checksum_path.unlink()
    (folder / f"{old_name}.sha256").write_text(checksum, encoding="utf-8")
    assert len(verify_folder(folder, max_age=timedelta(hours=31))) == 2
    with pytest.raises(BackupError, match="newest backup of stopped is from"):
        verify_folder(folder, max_age=timedelta(hours=26))


def test_restore_gives_the_data_back(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db")
    backup: Backup = take(database, tmp_path / "backups")
    assert restore(backup.path, tmp_path / "new" / "app.db") is None
    assert log_length(tmp_path / "new" / "app.db") == 200


def test_restore_refuses_an_existing_database_and_renames_it_when_told_to(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db", rows=5)
    backup: Backup = take(database, tmp_path / "backups")
    # A program that stopped without closing leaves its newest changes in the WAL file.
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute('PRAGMA wal_autocheckpoint = 0');"
                "c.execute('INSERT INTO log(amount) VALUES (0)'); c.execute('UPDATE account SET moves = moves + 1');"
                "c.commit(); os._exit(0)"
            ),
            str(database),
        ],
        check=True,
    )
    assert database.with_name("app.db-wal").stat().st_size > 0
    with pytest.raises(BackupError, match="already has app.db, app.db-wal"):
        restore(backup.path, database)
    aside: Path | None = restore(backup.path, database, replace=True)
    assert aside is not None
    assert not database.with_name("app.db-wal").exists()
    assert log_length(database) == 5
    assert log_length(aside) == 6


def test_restore_refuses_a_leftover_wal_file_even_when_the_database_is_gone(tmp_path: Path) -> None:
    backup: Backup = take(make_database(tmp_path / "app.db"), tmp_path / "backups")
    (tmp_path / "other.db-wal").write_bytes(b"left from before")
    with pytest.raises(BackupError, match="other.db-wal"):
        restore(backup.path, tmp_path / "other.db")


def test_restore_of_a_damaged_backup_leaves_the_database_alone(tmp_path: Path) -> None:
    database: Path = make_database(tmp_path / "app.db")
    backup: Backup = take(database, tmp_path / "backups")
    os.truncate(backup.path, 5000)
    before: set[str] = files_in(tmp_path)
    with pytest.raises(BackupError, match="does not match its checksum"):
        restore(backup.path, database, replace=True)
    with pytest.raises(BackupError, match="is not a backup of this package"):
        restore(database, tmp_path / "other.db")
    assert files_in(tmp_path) == before
    assert log_length(database) == 200
