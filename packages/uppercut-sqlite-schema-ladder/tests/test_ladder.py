from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Final, TypedDict

import pytest
from uppercut_sqlite_schema_ladder import Climb, Ladder, SchemaError, SchemaState, climb_schema, inspect_schema
from uppercut_sqlite_schema_ladder.ladder import SchemaKind

Check = TypedDict("Check", {"sql": str, "is": "str | int"})
ClimbCase = TypedDict("ClimbCase", {"from": int, "to": int})


class StateCase(TypedDict):
    kind: SchemaKind
    version: int


class AfterCase(TypedDict):
    userVersion: int
    applicationId: int
    rows: list[Check]


class LadderCase(TypedDict, total=False):
    applicationId: int
    steps: list[str]


class Case(TypedDict, total=False):
    name: str
    ladder: str
    steps: list[str]
    file: str
    recognize: int | None
    inspect: StateCase
    climb: ClimbCase
    after: AfterCase
    error: str


class CaseFile(TypedDict):
    ladders: dict[str, LadderCase]
    cases: list[Case]


def _read_cases() -> CaseFile:
    path: Path = Path(__file__).parent / "cases" / "ladder.json"
    # The file is this package's own, so its shape is taken as written.
    cases: CaseFile = json.loads(path.read_text(encoding="utf-8"))
    return cases


CASES: Final[CaseFile] = _read_cases()
SCHEMA: Final[str] = "SELECT type, name, sql FROM sqlite_master ORDER BY 1, 2"


def _ladder_of(case: Case) -> Ladder:
    named: LadderCase = CASES["ladders"].get(case.get("ladder", ""), {})
    recognize: Callable[[sqlite3.Connection, int], int | None] | None = None
    if "recognize" in case:
        answer: int | None = case["recognize"]

        def recognize(_connection: sqlite3.Connection, _version: int) -> int | None:
            return answer

    return Ladder(case.get("steps", named.get("steps", [])), named.get("applicationId"), recognize)


def _only(connection: sqlite3.Connection, sql: str) -> object:
    row: object = connection.execute(sql).fetchone()
    return row[0] if isinstance(row, tuple) else None


def _contents(connection: sqlite3.Connection) -> object:
    """Everything a refused climb has to leave alone."""
    names: list[tuple[str]] = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return (
        connection.execute(SCHEMA).fetchall(),
        [connection.execute(f"SELECT * FROM {name}").fetchall() for (name,) in names],
        [_only(connection, f"PRAGMA {name}") for name in ("user_version", "application_id", "foreign_keys")],
    )


def test_there_are_cases() -> None:
    assert len(CASES["cases"]) > 15


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda case: case["name"])
def test_shared_case(case: Case) -> None:
    connection: sqlite3.Connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(case["file"])
    ladder: Ladder = _ladder_of(case)
    before: object = _contents(connection)

    if "error" in case:
        with pytest.raises(SchemaError) as refused:
            climb_schema(connection, ladder)
        assert refused.value.code == case["error"]
        assert _contents(connection) == before
        return

    newest: int = len(ladder.steps)
    assert inspect_schema(connection, ladder) == SchemaState(case["inspect"]["kind"], case["inspect"]["version"])
    assert _contents(connection) == before
    assert climb_schema(connection, ladder) == Climb(case["climb"]["from"], case["climb"]["to"])
    assert _only(connection, "PRAGMA user_version") == case["after"]["userVersion"]
    assert _only(connection, "PRAGMA application_id") == case["after"]["applicationId"]
    assert _only(connection, "PRAGMA foreign_keys") == 1
    for check in case["after"]["rows"]:
        assert _only(connection, check["sql"]) == check["is"]
    assert inspect_schema(connection, ladder) == SchemaState("current", newest)
    assert climb_schema(connection, ladder) == Climb(newest, newest)


@pytest.mark.parametrize("name", CASES["ladders"])
def test_every_older_version_ends_at_one_schema(name: str) -> None:
    given: LadderCase = CASES["ladders"][name]
    ladder: Ladder = Ladder(given["steps"], given.get("applicationId"))
    fresh: sqlite3.Connection = sqlite3.connect(":memory:")
    climb_schema(fresh, ladder)
    for version in range(1, len(ladder.steps) + 1):
        older: sqlite3.Connection = sqlite3.connect(":memory:")
        climb_schema(older, Ladder(ladder.steps[:version], ladder.application_id))
        assert climb_schema(older, ladder) == Climb(version, len(ladder.steps))
        assert older.execute(SCHEMA).fetchall() == fresh.execute(SCHEMA).fetchall()


def _add_title(connection: sqlite3.Connection) -> None:
    connection.execute("ALTER TABLE notes ADD COLUMN title TEXT")
    connection.execute("INSERT INTO notes (title) VALUES ('added')")


TWO_STEPS: Final[Ladder] = Ladder(["CREATE TABLE notes (id INTEGER PRIMARY KEY)", _add_title])


def _start_climber(path: Path, seconds: int) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("climber.py")), str(path), str(seconds)],
        stdout=subprocess.PIPE,
        text=True,
    )


def _make_old_file(path: Path) -> None:
    connection: sqlite3.Connection = sqlite3.connect(path)
    connection.executescript("CREATE TABLE notes (id INTEGER PRIMARY KEY); PRAGMA user_version = 1;")
    connection.close()


def test_one_of_two_processes_climbs(tmp_path: Path) -> None:
    path: Path = tmp_path / "app.sqlite"
    _make_old_file(path)
    with _start_climber(path, 2) as first:
        assert first.stdout is not None
        assert first.stdout.readline() == "in step\n"
        # The second one sees version 1 and then waits for the lock that the first one holds.
        with _start_climber(path, 0) as second:
            assert second.communicate(timeout=30)[0] == "2\n"
        assert first.stdout.read() == "1\n"
    connection: sqlite3.Connection = sqlite3.connect(path)
    assert _only(connection, "SELECT count(*) FROM notes") == 1
    connection.close()


def test_a_killed_process_leaves_the_old_file(tmp_path: Path) -> None:
    path: Path = tmp_path / "app.sqlite"
    _make_old_file(path)
    with _start_climber(path, 600) as process:
        assert process.stdout is not None
        assert process.stdout.readline() == "in step\n"
        process.kill()
    connection: sqlite3.Connection = sqlite3.connect(path)
    assert inspect_schema(connection, TWO_STEPS) == SchemaState("behind", 1)
    assert climb_schema(connection, TWO_STEPS) == Climb(1, 2)
    connection.close()


def test_a_refused_file_keeps_every_byte(tmp_path: Path) -> None:
    path: Path = tmp_path / "other.sqlite"
    connection: sqlite3.Connection = sqlite3.connect(path)
    connection.executescript("CREATE TABLE invoices (id INTEGER PRIMARY KEY); INSERT INTO invoices VALUES (1);")
    before: str = sha256(path.read_bytes()).hexdigest()
    with pytest.raises(SchemaError, match="nothing shows that they are this app's"):
        climb_schema(connection, TWO_STEPS)
    connection.close()
    assert sha256(path.read_bytes()).hexdigest() == before


def test_a_row_factory_and_an_open_transaction() -> None:
    connection: sqlite3.Connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    assert climb_schema(connection, TWO_STEPS) == Climb(0, 2)
    connection.execute("INSERT INTO notes (title) VALUES ('open')")
    with pytest.raises(SchemaError, match="has a transaction open"):
        climb_schema(connection, TWO_STEPS)
    assert connection.in_transaction


def test_a_step_may_not_end_the_transaction() -> None:
    connection: sqlite3.Connection = sqlite3.connect(":memory:")
    with pytest.raises(SchemaError, match="step 1 ended the transaction"):
        climb_schema(connection, Ladder(["CREATE TABLE a (id INTEGER); COMMIT;"]))


@pytest.mark.parametrize("application_id", [0, -1, 2**31])
def test_an_application_id_sqlite_cannot_keep(application_id: int) -> None:
    with pytest.raises(SchemaError, match="1 to 2147483647"):
        climb_schema(sqlite3.connect(":memory:"), Ladder(["SELECT 1"], application_id))
