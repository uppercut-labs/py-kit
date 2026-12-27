"""The shared cases, which the TypeScript package runs too."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

import pytest
from uppercut_tool_events import (
    MAX_LINE_BYTES,
    Cancelled,
    EventReader,
    EventWriter,
    Failed,
    Fault,
    Finished,
    StreamEnd,
    ToolEvent,
    exit_code_fits,
    read_events,
)
from uppercut_tool_events.reader import assert_never

CASES: Final[Path] = Path(__file__).parent / "cases"
HELLO: Final[str] = json.dumps(
    {
        "type": "hello",
        "seq": 0,
        "t_ms": 0,
        "schema": "example-events",
        "schema_version": "1.0",
        "tool": "t",
        "tool_version": "1",
    }
)


def read_cases(name: str) -> list[dict[str, object]]:
    file: object = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(file, dict)
    cases: object = file["cases"]
    assert isinstance(cases, list) and cases, f"cases/{name}.json has no cases"
    return cases


def by_name(case: dict[str, object]) -> str:
    return str(case["name"])


def plain(end: StreamEnd) -> dict[str, object]:
    match end:
        case Finished():
            return {"kind": "result"}
        case Failed(code=code, message=message, details=details):
            return {"kind": "error", "code": code, "message": message, "details": details}
        case Cancelled(reason=reason):
            return {"kind": "cancelled"} if reason is None else {"kind": "cancelled", "reason": reason}
        case Fault(code=code, rule=rule, line=line):
            return {"kind": "fault", "code": code, "rule": rule, "line": line}
    assert_never(end)


@pytest.mark.parametrize("case", read_cases("streams"), ids=by_name)
def test_streams(case: dict[str, object]) -> None:
    lines: object = case["lines"]
    schema: object = case["schema"]
    contract: object = case.get("contract")
    assert isinstance(lines, list)
    assert schema is None or isinstance(schema, str)
    assert contract is None or isinstance(contract, str)
    events: list[ToolEvent]
    end: StreamEnd
    events, end = read_events(
        lines, schema, contract=contract, format="api-version" if case.get("format") == "api-version" else "hello"
    )
    assert plain(end) == case["end"]
    reader: EventReader = EventReader(
        schema, contract=contract, format="api-version" if case.get("format") == "api-version" else "hello"
    )
    assert sum(isinstance(reader.feed(line), Fault) for line in lines) <= 1, "one fault, then nothing"
    assert len(events) == case["events"]
    exit_code: object = case.get("exit_code")
    problems: object = case["problems"]
    assert isinstance(problems, list)
    if isinstance(exit_code, int) and not isinstance(end, Fault):
        assert exit_code_fits(end, exit_code) is not any(problem["rule"] == "exit-code" for problem in problems)


def perform(writer: EventWriter, call: dict[str, object]) -> bool:
    fields: object = call.get("fields", {})
    details: object = call.get("details", {})
    assert isinstance(fields, dict) and isinstance(details, dict)
    code: str = str(call.get("code"))
    message: str = str(call.get("message"))
    match call["call"]:
        case "emit":
            return writer.emit(str(call["type"]), fields)
        case "stage":
            return writer.stage(str(call["stage"]), fields)
        case "progress":
            fraction: object = call["fraction"]
            assert fraction is None or isinstance(fraction, (int, float))
            return writer.progress(fraction, fields)
        case "warning":
            return writer.warning(code, message, details)
        case "result":
            return writer.result(fields)
        case "error":
            return writer.error(code, message, details)
        case "cancelled":
            return writer.cancelled("stdin_closed", fields)
    raise AssertionError(f"no call {call['call']}")


@pytest.mark.parametrize("case", read_cases("writer"), ids=by_name)
def test_writer(case: dict[str, object]) -> None:
    clock_ms: object = case["clock_ms"]
    calls: object = case["calls"]
    assert isinstance(clock_ms, list) and isinstance(calls, list)
    clock: Iterator[float] = iter(clock_ms)
    written: list[str] = []
    writer: EventWriter = EventWriter(
        "example-events",
        tool="example-tool",
        tool_version="1.2.3",
        pid=4242,
        write=written.append,
        now_ms=lambda: next(clock),
    )
    for call in calls:
        if call.get("throws"):
            with pytest.raises(ValueError):
                perform(writer, call)
        else:
            assert perform(writer, call)
    assert [json.loads(line) for line in written] == case["lines"]
    assert all(line.index("\n") == len(line) - 1 for line in written)


def test_a_line_at_the_limit_is_read_and_one_more_is_not() -> None:
    frame: str = '{"type":"text","seq":1,"t_ms":1,"text":""}'
    longest: str = frame.replace('""', '"' + "é" * ((MAX_LINE_BYTES - len(frame)) // 2) + '"')
    assert len(longest.encode()) == MAX_LINE_BYTES
    reader: EventReader = EventReader("example-events")
    reader.feed(HELLO)
    assert isinstance(reader.feed(f"{longest}\n"), ToolEvent)
    stricter: EventReader = EventReader("example-events")
    stricter.feed(HELLO)
    read: ToolEvent | Fault | None = stricter.feed(f"{longest} ")
    assert isinstance(read, Fault) and read.rule == "line-too-long"


def test_the_writer_says_when_the_reader_has_gone() -> None:
    calls: list[str] = []

    def write(line: str) -> None:
        calls.append(line)
        if len(calls) == 2:
            raise BrokenPipeError

    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=write)
    assert not writer.stage("a")
    assert not writer.cancelled("stdin_closed")
    assert len(calls) == 2


def test_the_writer_repairs_what_json_cannot_hold() -> None:
    written: list[str] = []
    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=written.append)
    writer.emit("speed", {"speed": float("inf"), "names": ["a\udcffb", ("c",)]})
    last: object = json.loads(written[-1])
    assert isinstance(last, dict)
    assert last["speed"] is None
    assert last["names"] == ["a\N{REPLACEMENT CHARACTER}b", ["c"]]


def test_a_real_program_writes_bytes_the_reader_takes() -> None:
    program: str = (
        "from uppercut_tool_events import EventWriter\n"
        "writer = EventWriter('example-events', tool='t', tool_version='1')\n"
        "writer.stage('préparation')\n"
        "writer.result()\n"
    )
    # An encoding that cannot hold é, as on an old Windows console: the writer must not depend on it.
    ran: subprocess.CompletedProcess[bytes] = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, check=True, env={**os.environ, "PYTHONIOENCODING": "ascii"}
    )
    events: list[ToolEvent]
    end: StreamEnd
    events, end = read_events(ran.stdout.decode().split("\n"), "example-events")
    assert isinstance(end, Finished)
    assert events[1].fields == {"stage": "préparation"}


def test_threads_that_write_at_once_keep_the_numbering() -> None:
    written: list[str] = []
    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=written.append)

    def write_many() -> None:
        for _ in range(2000):
            writer.emit("level")

    before: float = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        threads: list[threading.Thread] = [threading.Thread(target=write_many) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        sys.setswitchinterval(before)
    assert [json.loads(line)["seq"] for line in written] == list(range(8001))


def test_a_signal_handler_may_report_the_cancel_while_a_line_is_written() -> None:
    written: list[str] = []

    def write(line: str) -> None:
        written.append(line)
        if '"level"' in line:
            writer.cancelled("signal")

    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=write)
    writer.emit("level")
    assert [json.loads(line)["type"] for line in written] == ["hello", "level", "cancelled"]


@pytest.mark.parametrize(
    "wrong", [{"schema": ""}, {"tool": ""}, {"tool_version": ""}, {"contract": ""}, {"schema_version": "2.0"}], ids=str
)
def test_the_writer_refuses_a_hello_that_no_reader_takes(wrong: dict[str, str]) -> None:
    written: list[str] = []
    names: dict[str, str] = {"schema": "example-events", "tool": "t", "tool_version": "1", **wrong}
    with pytest.raises(ValueError):
        EventWriter(
            names["schema"],
            tool=names["tool"],
            tool_version=names["tool_version"],
            schema_version=names.get("schema_version", "1.0"),
            contract=names.get("contract"),
            write=written.append,
        )
    assert written == []


def test_details_may_be_any_mapping_and_an_odd_file_name_may_be_a_key() -> None:
    written: list[str] = []
    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=written.append)
    writer.error("NOT_FOUND", "gone", MappingProxyType({"caf\udce9": 1}))
    assert json.loads(written[-1])["details"] == {"caf\ufffd": 1}


def test_the_writer_does_not_write_null_for_a_message() -> None:
    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=lambda line: None)
    with pytest.raises(ValueError):
        writer.error("DISK_FULL", cast(str, None))


@pytest.mark.parametrize("number", [10**400, -(10**400), 10**5000], ids=["big", "negative", "past Python's own limit"])
def test_a_whole_number_that_no_double_holds_is_written_as_null(number: int) -> None:
    written: list[str] = []
    writer: EventWriter = EventWriter("example-events", tool="t", tool_version="1", write=written.append)
    writer.emit("size", {"bytes": number})
    writer.result()
    events: list[ToolEvent]
    end: StreamEnd
    events, end = read_events(written, "example-events")
    assert isinstance(end, Finished), end
    assert events[1].fields == {"bytes": None}


def test_the_exit_code_stays_the_tools_own_when_the_reader_has_gone() -> None:
    program: str = (
        "import sys\n"
        "from uppercut_tool_events import EventWriter\n"
        "sys.stdin.readline()\n"
        "writer = EventWriter('example-events', tool='t', tool_version='1')\n"
        "assert not writer.stage('cleaning')\n"
        "writer.cancelled('stdin_closed')\n"
        "sys.exit(130)\n"
    )
    tool: subprocess.Popen[bytes] = subprocess.Popen(
        [sys.executable, "-c", program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    assert tool.stdin is not None and tool.stdout is not None and tool.stderr is not None
    # The app is gone before the tool says its first word.
    tool.stdout.close()
    tool.stdin.write(b"\n")
    tool.stdin.close()
    said: bytes = tool.stderr.read()
    tool.stderr.close()
    tool.wait(timeout=30)
    assert (tool.returncode, said) == (130, b"")
