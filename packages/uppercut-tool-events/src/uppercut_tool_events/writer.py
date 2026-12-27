"""Writing a tool's lines from Python."""

import json
import math
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from typing import Final, Literal, TypeAlias

from uppercut_tool_events.reader import EVENTS_MAJOR, MAX_LINE_BYTES, has_right_fields, major_of, null_field

CancelReason: TypeAlias = Literal["stdin_closed", "command", "signal"]

_NO_FIELDS: Final[Mapping[str, object]] = {}
_LAST_TYPES: Final[frozenset[str]] = frozenset({"result", "error", "cancelled"})
_NAMED_TYPES: Final[frozenset[str]] = _LAST_TYPES | {"hello", "stage", "progress", "warning"}
_LONE_SURROGATE: Final[re.Pattern[str]] = re.compile("[\ud800-\udfff]")
_CODE: Final[re.Pattern[str]] = re.compile(r"[A-Z][A-Z0-9_]*")


def _now_ms() -> float:
    return time.monotonic() * 1000


def _write_stdout(line: str) -> None:
    # The bytes themselves: text mode writes \r\n on Windows and may use another encoding.
    try:
        sys.stdout.buffer.write(line.encode())
        sys.stdout.buffer.flush()
    except OSError:
        _let_go_of_stdout()
        raise


def _let_go_of_stdout() -> None:
    """Python writes what is left in the buffer once more when it exits, and a closed pipe then turns any exit code into 120."""
    nowhere: int = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(nowhere, sys.stdout.fileno())
    finally:
        os.close(nowhere)


class EventWriter:
    """Writes `hello` when it is made, before the arguments are checked, and numbers every event after it.

    Every call returns `False` once the reader has gone. Treat that as stdin closing: stop and clean up. A call that
    breaks the rule raises `ValueError` and writes nothing. `write` takes one line with its newline, and raises
    `OSError` when the pipe is closed. `now_ms` must never go back, so do not hand it `time.time`. Any thread may call
    it, such as one that waits for stdin to close.
    """

    def __init__(
        self,
        schema: str,
        *,
        tool: str,
        tool_version: str,
        schema_version: str = "1.0",
        contract: str | None = None,
        pid: int | None = None,
        write: Callable[[str], None] = _write_stdout,
        now_ms: Callable[[], float] = _now_ms,
    ) -> None:
        if major_of(schema_version) != EVENTS_MAJOR:
            raise ValueError(f'schema_version is 1.x, not "{schema_version}"')
        # Not a plain lock: a signal handler may report the cancel while the same thread is writing.
        self._lock: threading.RLock = threading.RLock()
        self._write: Callable[[str], None] = write
        self._now_ms: Callable[[], float] = now_ms
        self._started_ms: float = now_ms()
        self._seq: int = 0
        self._last_ms: int = 0
        self._has_ended: bool = False
        self._has_reader: bool = True
        hello: dict[str, object] = {
            "schema": schema,
            "schema_version": schema_version,
            "tool": tool,
            "tool_version": tool_version,
        }
        if contract is not None:
            hello["contract"] = contract
        hello["pid"] = os.getpid() if pid is None else pid
        self._put("hello", hello, _NO_FIELDS)

    def emit(self, event_type: str, fields: Mapping[str, object] = _NO_FIELDS) -> bool:
        """An event type of the tool's own. The types the rule names have a method each."""
        if event_type == "" or event_type in _NAMED_TYPES:
            raise ValueError(f'"{event_type}" is not an event type of the tool\'s own')
        return self._put(event_type, _NO_FIELDS, fields)

    def stage(self, name: str, fields: Mapping[str, object] = _NO_FIELDS) -> bool:
        return self._put("stage", {"stage": name}, fields)

    def progress(self, fraction: float | None, fields: Mapping[str, object] = _NO_FIELDS) -> bool:
        """`fraction` is 0 to 1, or `None` while the total is not known. It never goes back."""
        if fraction is not None and not 0 <= fraction <= 1:
            raise ValueError(f"fraction goes from 0 to 1, not {fraction}")
        return self._put("progress", {"fraction": fraction}, fields)

    def warning(self, code: str, message: str, details: Mapping[str, object] = _NO_FIELDS) -> bool:
        """Something to know that does not end the job."""
        return self._put_coded("warning", code, message, details)

    def result(self, fields: Mapping[str, object] = _NO_FIELDS) -> bool:
        """The last line. Exit 0 after it."""
        return self._put("result", _NO_FIELDS, fields)

    def error(self, code: str, message: str, details: Mapping[str, object] = _NO_FIELDS) -> bool:
        """The last line. `code` is capitals and underscores, such as `DISK_FULL`. Exit 1 after it."""
        return self._put_coded("error", code, message, details)

    def cancelled(self, reason: CancelReason, fields: Mapping[str, object] = _NO_FIELDS) -> bool:
        """The last line. Exit 130 after it, or 128 plus the signal's number."""
        return self._put("cancelled", {"reason": reason}, fields)

    def _put_coded(self, event_type: str, code: str, message: str, details: Mapping[str, object]) -> bool:
        if not _CODE.fullmatch(code):
            raise ValueError(f'a code is like DISK_FULL, not "{code}"')
        return self._put(event_type, {"code": code, "message": message, "details": details}, _NO_FIELDS)

    def _put(self, event_type: str, own: Mapping[str, object], fields: Mapping[str, object]) -> bool:
        """`own` is what the call itself sets, and `fields` is the caller's."""
        with self._lock:
            return self._put_next(event_type, own, fields)

    def _put_next(self, event_type: str, own: Mapping[str, object], fields: Mapping[str, object]) -> bool:
        if self._has_ended:
            raise ValueError(f'"{event_type}" after the last event')
        taken: set[str] = ({"type", "seq", "t_ms"} | own.keys()) & fields.keys()
        if taken:
            raise ValueError(f'"{event_type}" may not carry a {sorted(taken)[0]} of its own')
        members: dict[str, object] = _plain_members({**own, **fields})
        if not has_right_fields(event_type, members) or null_field(event_type, members) is not None:
            raise ValueError(f'"{event_type}" with a field missing or wrong')
        elapsed: int = max(self._last_ms, math.floor(self._now_ms() - self._started_ms))
        event: dict[str, object] = {"type": _plain_text(event_type), "seq": self._seq, "t_ms": elapsed, **members}
        text: str = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode()) > MAX_LINE_BYTES:
            raise ValueError(f'"{event_type}" is over {MAX_LINE_BYTES} bytes')
        self._seq += 1
        self._last_ms = elapsed
        self._has_ended = event_type in _LAST_TYPES
        if self._has_reader:
            try:
                self._write(f"{text}\n")
            except OSError:
                self._has_reader = False
        return self._has_reader


def _plain(value: object) -> object:
    """JSON has no NaN, no reader takes a number past what a double holds, and an undecodable file name holds half characters."""
    if isinstance(value, (int, float)) and not _fits_a_double(value):
        return None
    if isinstance(value, str):
        return _plain_text(value)
    if isinstance(value, Mapping):
        return _plain_members(value)
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _fits_a_double(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _plain_text(text: str) -> str:
    return _LONE_SURROGATE.sub("\N{REPLACEMENT CHARACTER}", text)


def _plain_members(fields: Mapping[object, object] | Mapping[str, object]) -> dict[str, object]:
    return {_plain_text(str(name)): _plain(value) for name, value in fields.items()}
