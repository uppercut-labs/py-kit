"""One process that climbs a ladder: `climber.py FILE SECONDS`. It says when it is inside the last step, and stays there."""

from __future__ import annotations

import sqlite3
import sys
import time

from uppercut_sqlite_schema_ladder import Ladder, climb_schema


def main(path: str, seconds: str) -> None:
    def slowly(connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE notes ADD COLUMN title TEXT")
        connection.execute("INSERT INTO notes (title) VALUES ('added')")
        print("in step", flush=True)
        time.sleep(float(seconds))

    ladder: Ladder = Ladder(["CREATE TABLE notes (id INTEGER PRIMARY KEY)", slowly])
    print(climb_schema(sqlite3.connect(path, timeout=20), ladder).before, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
