from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from uppercut_sqlite_backup_set.backups import Backup, hash_file, write_checksum


def make_database(path: Path, journal_mode: str = "wal", rows: int = 200) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"PRAGMA journal_mode = {journal_mode}").fetchone()
        connection.execute("CREATE TABLE account (id INTEGER PRIMARY KEY, balance INTEGER, moves INTEGER)")
        connection.execute("CREATE TABLE log (id INTEGER PRIMARY KEY, amount INTEGER, note TEXT)")
        connection.execute(f"INSERT INTO account VALUES (1, 500, {rows}), (2, 500, {rows})")
        connection.executemany("INSERT INTO log(amount, note) VALUES (0, ?)", [("x" * 2000,) for _ in range(rows)])
        connection.commit()
    return path


def damage_quietly(path: Path) -> None:
    """Damage that SQLite opens, reads and copies without a word, and only an integrity check finds."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE quiet (value TEXT)")
        connection.execute("INSERT INTO quiet VALUES (NULL)")
        connection.execute("PRAGMA writable_schema = ON")
        try:
            connection.execute(
                "UPDATE sqlite_master SET sql = 'CREATE TABLE quiet (value TEXT NOT NULL)' WHERE name = 'quiet'"
            )
        except sqlite3.OperationalError as error:
            # The SQLite that comes with macOS is built this way.
            pytest.skip(f"this SQLite keeps a test from damaging a database: {error}")
        connection.commit()


def log_length(path: Path) -> int:
    """How many moves the log has, after checking that the snapshot is a whole one."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        total: tuple[int] = connection.execute("SELECT sum(balance) FROM account").fetchone()
        moves: list[tuple[int]] = connection.execute("SELECT moves FROM account").fetchall()
        length: tuple[int] = connection.execute("SELECT count(*) FROM log").fetchone()
    assert total == (1000,)
    assert moves == [length, length]
    return length[0]


def make_backup(folder: Path, taken_at: datetime, name: str = "app") -> Backup:
    """A file that has a backup's name and a right checksum. Its content is not a database."""
    folder.mkdir(parents=True, exist_ok=True)
    path: Path = folder / f"{name}-{taken_at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}.db"
    path.write_text(f"{name} {taken_at}", encoding="utf-8")
    backup: Backup = Backup(path=path, name=name, taken_at=taken_at)
    write_checksum(backup.checksum_path, hash_file(path), path.name)
    return backup


def files_in(folder: Path) -> set[str]:
    return {path.name for path in folder.iterdir()}


@pytest.fixture
def start_writer() -> Iterator[Callable[[Path], None]]:
    running: list[subprocess.Popen[str]] = []

    def start(database: Path) -> None:
        process: subprocess.Popen[str] = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("writer.py")), str(database)],
            stdout=subprocess.PIPE,
            text=True,
        )
        running.append(process)
        assert process.stdout is not None
        assert process.stdout.readline() == "ready\n"

    yield start
    for process in running:
        process.kill()
        process.wait()
        if process.stdout is not None:
            process.stdout.close()
