"""The ladder: a list of schema changes in which a change's place is its version.

Every pending step runs in one transaction that holds the write lock, so the file ends up at the newest version or
exactly as it was. The rule and its cases are shared with the TypeScript and Swift versions of this package.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

MAX_APPLICATION_ID: Final[int] = 0x7FFF_FFFF

# One schema change: SQL, or a function for a change that SQL alone cannot make. A function must not commit.
Step: TypeAlias = "str | Callable[[sqlite3.Connection], None]"

SchemaErrorCode: TypeAlias = Literal["bad-ladder", "newer", "not-ours", "step-failed", "broken-references"]
SchemaKind: TypeAlias = Literal["fresh", "current", "behind"]


class SchemaError(Exception):
    """Why a file was not brought up to date. `code` says which kind of reason it is."""

    def __init__(self, code: SchemaErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: SchemaErrorCode = code


@dataclass(frozen=True)
class Ladder:
    """`steps` is append only: a released step is never edited, moved or taken out.

    `application_id` marks the file as this app's through PRAGMA application_id. Any positive 32-bit number will do,
    the same one for ever.

    `recognize` is asked about a file that has tables and nothing that says whose it is. It gets the connection and
    the user_version, and answers the version the schema really is at, which can be 0, or None for a file that is not
    this app's.
    """

    steps: Sequence[Step]
    application_id: int | None = None
    recognize: Callable[[sqlite3.Connection, int], int | None] | None = None


@dataclass(frozen=True)
class SchemaState:
    """An empty file (`fresh`), a file at the newest version (`current`), or one with steps to climb (`behind`)."""

    kind: SchemaKind
    version: int


@dataclass(frozen=True)
class Climb:
    """The version a file was at, and the one it is at now."""

    before: int
    after: int


def _read_int(connection: sqlite3.Connection, sql: str) -> int:
    # A connection's row_factory belongs to its owner, so this reads through a cursor that has none.
    cursor: sqlite3.Cursor = connection.cursor()
    cursor.row_factory = None
    row: object = cursor.execute(sql).fetchone()
    value: object = row[0] if isinstance(row, tuple) else None
    if not isinstance(value, int):
        raise TypeError(f"{sql} gave no number")
    return value


def _require_ladder(ladder: Ladder) -> None:
    if not ladder.steps:
        raise SchemaError("bad-ladder", "The ladder has no steps")
    if ladder.application_id is not None and not 0 < ladder.application_id <= MAX_APPLICATION_ID:
        raise SchemaError("bad-ladder", "application_id must be a whole number from 1 to 2147483647")


def inspect_schema(connection: sqlite3.Connection, ladder: Ladder) -> SchemaState:
    """Say where a file stands and change nothing.

    Raises SchemaError for a file from a newer build and for one that is not this app's. Call it before
    `climb_schema` to make a backup when the answer is `behind`.
    """
    _require_ladder(ladder)
    newest: int = len(ladder.steps)
    file_id: int = _read_int(connection, "PRAGMA application_id")
    user_version: int = _read_int(connection, "PRAGMA user_version")
    is_empty: bool = _read_int(connection, "SELECT count(*) FROM sqlite_master") == 0

    if file_id == 0 and user_version == 0 and is_empty:
        return SchemaState("fresh", 0)
    if file_id not in (0, ladder.application_id):
        raise SchemaError(
            "not-ours", f"This file belongs to another app (application_id {file_id}). It was not changed"
        )
    is_marked: bool = file_id != 0 or (ladder.application_id is None and user_version != 0)
    version: int | None = user_version
    if not is_marked:
        version = None if ladder.recognize is None else ladder.recognize(connection, user_version)
    if version is None or version < 0:
        raise SchemaError(
            "not-ours", "This file has tables, and nothing shows that they are this app's. It was not changed"
        )
    if version > newest:
        raise SchemaError(
            "newer",
            f"This file is from a newer build (schema {version}, and this build knows {newest}). It was not changed",
        )
    return SchemaState("current" if version == newest and is_marked else "behind", version)


def _statements(sql: str) -> Iterator[str]:
    """Split a script where SQLite itself says a statement is complete.

    `executescript` would be simpler, but it commits the open transaction first.
    """
    draft: str = ""
    for piece in sql.split(";"):
        draft += piece + ";"
        if sqlite3.complete_statement(draft):
            yield draft
            draft = ""
    # The split added one semicolon after the last piece. What is left is a comment, space or an unfinished statement.
    if draft.strip(" \t\r\n;"):
        yield draft[:-1]


def _run_step(connection: sqlite3.Connection, step: Step, version: int) -> None:
    try:
        if isinstance(step, str):
            for statement in _statements(step):
                connection.execute(statement)
        else:
            step(connection)
    except Exception as error:
        raise SchemaError("step-failed", f"Schema step {version} failed: {error}") from error
    if not connection.in_transaction:
        raise SchemaError(
            "step-failed",
            f"Schema step {version} ended the transaction. Leave BEGIN and COMMIT out of the steps",
        )


def _broken_references(connection: sqlite3.Connection) -> Counter[str]:
    """How many rows of each table point at a row that is not there."""
    cursor: sqlite3.Cursor = connection.cursor()
    cursor.row_factory = None
    return Counter(str(row[0]) for row in cursor.execute("PRAGMA foreign_key_check"))


def _broken_already(connection: sqlite3.Connection) -> Counter[str]:
    """The rows that were broken before the steps. A schema that cannot be checked yet may be what a step repairs."""
    try:
        return _broken_references(connection)
    except sqlite3.Error:
        return Counter()


def _refuse_new_broken_references(connection: sqlite3.Connection, before: Counter[str]) -> None:
    # A row that was broken before the climb stays as it is: the steps did not do it, and a refusal would lock its
    # owner out for good.
    for table, count in _broken_references(connection).items():
        if count > before[table]:
            raise SchemaError(
                "broken-references", f"The schema steps left rows in {table} that point at rows that are not there"
            )


def _climb_locked(connection: sqlite3.Connection, ladder: Ladder) -> Climb:
    # Looked at again under the lock, because another process may have climbed since.
    state: SchemaState = inspect_schema(connection, ladder)
    newest: int = len(ladder.steps)
    if state.kind == "current":
        return Climb(newest, newest)
    broken_before: Counter[str] = _broken_already(connection)
    for version, step in enumerate(ladder.steps[state.version :], start=state.version + 1):
        _run_step(connection, step, version)
    _refuse_new_broken_references(connection, broken_before)
    connection.execute(f"PRAGMA user_version = {newest}")
    if ladder.application_id is not None:
        connection.execute(f"PRAGMA application_id = {ladder.application_id}")
    return Climb(state.version, newest)


def climb_schema(connection: sqlite3.Connection, ladder: Ladder) -> Climb:
    """Bring the file to the newest version, or leave it exactly as it was and raise SchemaError.

    Foreign keys are not enforced while the steps run, which is what lets one rebuild a table, and every reference is
    checked before the commit. The connection must not have a transaction open.
    """
    if connection.in_transaction:
        raise SchemaError("bad-ladder", "Commit or roll back before climbing: the connection has a transaction open")
    if inspect_schema(connection, ladder).kind == "current":
        return Climb(len(ladder.steps), len(ladder.steps))
    had_foreign_keys: bool = _read_int(connection, "PRAGMA foreign_keys") == 1
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            climb: Climb = _climb_locked(connection, ladder)
            connection.execute("COMMIT")
            return climb
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    finally:
        if had_foreign_keys:
            connection.execute("PRAGMA foreign_keys = ON")
