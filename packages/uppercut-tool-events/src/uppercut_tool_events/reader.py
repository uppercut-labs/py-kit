"""Reading a tool's lines: one line in, one event or one fault out."""

import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal, NoReturn, TypeAlias

MAX_LINE_BYTES: Final[int] = 1024 * 1024
"""A line may hold this many bytes, its newline not counted."""
EVENTS_MAJOR: Final[int] = 1
"""The major version of the event rule, the 1 in `--events 1`."""

_LARGEST_WHOLE: Final[int] = 2**53 - 1
_DEEPEST: Final[int] = 64
"""How deep lists and objects may go, the event itself counted. Some JSON parsers stop at 128."""
_ESCAPES: Final[re.Pattern[str]] = re.compile(
    r"\\(?:u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|u[dD][89a-fA-F][0-9a-fA-F]{2}|.)", re.DOTALL
)
"""One whole escape: a surrogate pair, half of one, or any other, so that `\\\\ud800` is no half."""
_BLANK: Final[re.Pattern[str]] = re.compile(r"[ \t\r]*")
_VERSION: Final[re.Pattern[str]] = re.compile(r"([0-9]{1,6})\.[0-9]+")

_OPTIONAL_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "hello": ("contract",),
    "warning": ("message", "details"),
    "error": ("message", "details"),
    "cancelled": ("reason",),
}
"""The fields a tool may leave out, by the event that has them."""

StreamFormat: TypeAlias = Literal["hello", "api-version"]
"""The rule, or the older lines that carry `api_version` and no `hello`."""

FaultCode: TypeAlias = Literal["TOOL_PROTOCOL", "TOOL_INCOMPATIBLE", "TOOL_CRASHED"]


@dataclass(frozen=True)
class ToolEvent:
    """One event. `fields` holds everything but the three that every event has."""

    type: str
    seq: int
    t_ms: int
    fields: Mapping[str, object]


@dataclass(frozen=True)
class Fault:
    """The stream broke the rule. `line` counts from 1, and 0 is the stream as a whole."""

    code: FaultCode
    rule: str
    line: int
    message: str


@dataclass(frozen=True)
class Finished:
    event: ToolEvent


@dataclass(frozen=True)
class Failed:
    code: str
    message: str
    details: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Cancelled:
    """`reason` is `stdin_closed`, `command` or `signal`, when the tool said."""

    reason: str | None = None


StreamEnd: TypeAlias = Finished | Failed | Cancelled | Fault


class _Broken(Exception):
    def __init__(self, code: FaultCode, rule: str, message: str) -> None:
        super().__init__(message)
        self.code: FaultCode = code
        self.rule: str = rule
        self.message: str = message


class EventReader:
    """Reads one run of a tool.

    `schema` is the name `hello` must give, such as `example-events`. `None` takes any name, for a program that checks
    other tools.
    """

    def __init__(self, schema: str | None, *, contract: str | None = None, format: StreamFormat = "hello") -> None:
        self._schema: str | None = schema
        self._contract: str | None = contract
        self._format: StreamFormat = format
        self._line: int = 0
        self._next_seq: int = 0
        self._last_ms: int = 0
        self._has_fault: bool = False
        self._end: StreamEnd | None = None

    def feed(self, line: str) -> ToolEvent | Fault | None:
        """Take one line, with or without its newline. `None` is a blank line, or any line after a fault."""
        self._line += 1
        if self._has_fault:
            return None
        try:
            event: ToolEvent | None = self._read(line.removesuffix("\n"))
        except _Broken as broken:
            fault: Fault = Fault(broken.code, broken.rule, self._line, broken.message)
            self._has_fault = True
            # The first ending stands: whatever a tool prints after `result`, the result was made.
            self._end = self._end or fault
            return fault
        if event is not None:
            self._end = _end_of(event)
        return event

    def end(self) -> StreamEnd:
        """How the stream ended. Ask once the tool has exited and its last line was fed."""
        if self._end is None:
            return Fault("TOOL_CRASHED", "no-end", 0, "the tool ended without a result, an error or cancelled")
        return self._end

    def _read(self, line: str) -> ToolEvent | None:
        if len(line.encode("utf-8", "surrogatepass")) > MAX_LINE_BYTES:
            raise _Broken("TOOL_PROTOCOL", "line-too-long", f"a line over {MAX_LINE_BYTES} bytes")
        if _BLANK.fullmatch(line):
            return None
        try:
            value: object = json.loads(_with_whole_characters(line), parse_constant=_refuse_constant)
        except (ValueError, RecursionError):
            raise _Broken("TOOL_PROTOCOL", "not-json", f"a line that is not JSON: {line[:80]}") from None
        if not _is_plain_json(value, 1):
            raise _Broken("TOOL_PROTOCOL", "not-json", f"JSON not every reader takes: {line[:80]}")
        if not isinstance(value, dict):
            raise _Broken("TOOL_PROTOCOL", "not-an-object", f"a line that is not a JSON object: {line[:80]}")
        event_type: object = value.pop("type", None)
        if not isinstance(event_type, str) or event_type == "":
            raise _Broken("TOOL_PROTOCOL", "no-type", "an event without a type")
        if self._end is not None:
            raise _Broken("TOOL_PROTOCOL", "after-the-end", f'"{event_type}" after the last event')
        event: ToolEvent = (
            self._read_numbered(event_type, value) if self._format == "hello" else self._read_older(event_type, value)
        )
        return event

    def _read_numbered(self, event_type: str, fields: dict[str, object]) -> ToolEvent:
        seq: object = fields.pop("seq", None)
        if _whole(seq) != self._next_seq:
            raise _Broken("TOOL_PROTOCOL", "seq", f"seq {seq!r} where {self._next_seq} was due")
        t_ms: int | None = _whole(fields.pop("t_ms", None))
        if t_ms is None:
            raise _Broken("TOOL_PROTOCOL", "t_ms", f'"{event_type}" has no usable t_ms')
        event: ToolEvent = ToolEvent(event_type, self._next_seq, t_ms, fields)
        self._next_seq += 1
        if event.seq == 0 and event_type != "hello":
            raise _Broken("TOOL_PROTOCOL", "no-hello", f'the first event is "{event_type}", not hello')
        if event.seq > 0 and event_type == "hello":
            raise _Broken("TOOL_PROTOCOL", "second-hello", "a second hello")
        _check_fields(event)
        if event.seq == 0:
            self._check_hello(event)
        return event

    def _check_hello(self, event: ToolEvent) -> None:
        schema: object = event.fields["schema"]
        version: object = event.fields["schema_version"]
        is_known: bool = self._schema is None or schema == self._schema
        if not is_known or major_of(version) != EVENTS_MAJOR:
            raise _Broken("TOOL_INCOMPATIBLE", "schema", f"the tool speaks {schema} {version}")
        contract: object = event.fields.get("contract")
        if self._contract is not None and contract != self._contract:
            message: str = f"the tool names contract {contract or 'none'}, not {self._contract}"
            raise _Broken("TOOL_INCOMPATIBLE", "contract", message)

    def _read_older(self, event_type: str, fields: dict[str, object]) -> ToolEvent:
        if "api_version" not in fields:
            raise _Broken("TOOL_PROTOCOL", "api-version", "a line without api_version")
        version: object = fields.pop("api_version")
        if version != "1":
            raise _Broken("TOOL_INCOMPATIBLE", "api-version", f"api_version {version!r}")
        for name in ("seq", "t_ms"):
            fields.pop(name, None)
        elapsed: float | None = _amount(fields.get("elapsed_seconds"))
        if elapsed is not None and elapsed * 1000 + 0.5 <= _LARGEST_WHOLE:
            self._last_ms = math.floor(elapsed * 1000 + 0.5)
        if event_type == "progress":
            percent: object = fields.get("percent")
            fraction: float | None = _amount(percent)
            if percent is not None and fraction is None:
                raise _Broken("TOOL_PROTOCOL", "fields", "progress with an odd percent")
            fields["fraction"] = None if fraction is None else fraction / 100
        if event_type == "error":
            error: object = fields.pop("error", None)
            if not isinstance(error, dict) or not _is_text(error.get("code")):
                raise _Broken("TOOL_PROTOCOL", "fields", "error without its code")
            if error["code"] == "cancelled":
                event_type = "cancelled"
            else:
                message: object = error.get("message")
                fields.update(code=error["code"], message="" if message is None else message, details={})
        event: ToolEvent = ToolEvent(event_type, self._next_seq, self._last_ms, fields)
        self._next_seq += 1
        _check_fields(event)
        return event


def read_events(
    lines: Iterable[str], schema: str | None, *, contract: str | None = None, format: StreamFormat = "hello"
) -> tuple[list[ToolEvent], StreamEnd]:
    """Read a whole recording: an open file, or a finished tool's stdout split with `split("\\n")`.

    Not `splitlines`, which also splits at characters that JSON allows inside a string.
    """
    reader: EventReader = EventReader(schema, contract=contract, format=format)
    events: list[ToolEvent] = []
    for line in lines:
        read: ToolEvent | Fault | None = reader.feed(line)
        if isinstance(read, ToolEvent):
            events.append(read)
    return events, reader.end()


def exit_code_fits(end: StreamEnd, exit_code: int) -> bool:
    """Whether the exit code is the one the rule pairs with this ending. Nothing fits a fault."""
    match end:
        case Finished():
            return exit_code == 0
        case Failed():
            return 1 <= exit_code <= 125
        case Cancelled():
            return exit_code in (129, 130, 143)
        case Fault():
            return False
    assert_never(end)


def major_of(version: object) -> int | None:
    """The major of a version such as `1.0`, or `None` when it is not one."""
    match: re.Match[str] | None = _VERSION.fullmatch(version) if isinstance(version, str) else None
    return None if match is None else int(match[1])


def assert_never(value: NoReturn) -> NoReturn:
    """`typing.assert_never`, which Python 3.10 does not have."""
    raise AssertionError(f"unexpected {value!r}")


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def _with_whole_characters(line: str) -> str:
    """Half a character written as `\\ud800`, as an odd file name can be, becomes U+FFFD. The writers do the same."""
    return _ESCAPES.sub(lambda escape: r"\ufffd" if len(escape[0]) == 6 else escape[0], line)


def _is_plain_json(value: object, depth: int) -> bool:
    """Whether every language reads it the same: no number past what a double holds, and nothing nested too deep."""
    if isinstance(value, (int, float)):
        try:
            return math.isfinite(value)
        except OverflowError:
            return False
    if not isinstance(value, (dict, list)):
        return True
    items: Iterable[object] = value.values() if isinstance(value, dict) else value
    return depth <= _DEEPEST and all(_is_plain_json(item, depth + 1) for item in items)


def _whole(value: object) -> int | None:
    """A whole number from 0 that a double holds exactly. 1.0 is 1, and True is not."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= _LARGEST_WHOLE or value != int(value):
        return None
    return int(value)


def _amount(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _is_absent_or(is_right: Callable[[object], bool], fields: Mapping[str, object], name: str) -> bool:
    return fields.get(name) is None or is_right(fields[name])


def null_field(event_type: str, fields: Mapping[str, object]) -> str | None:
    """The first field that is null where the rule has it left out. A reader takes that, a writer does not write it."""
    for name in _OPTIONAL_FIELDS.get(event_type, ()):
        if name in fields and fields[name] is None:
            return name
    return None


def _check_fields(event: ToolEvent) -> None:
    if not has_right_fields(event.type, event.fields):
        raise _Broken("TOOL_PROTOCOL", "fields", f'"{event.type}" with a field missing or wrong')


def has_right_fields(event_type: str, fields: Mapping[str, object]) -> bool:
    """Whether the fields the rule names are there and right. Other fields and types are the tool's own."""
    is_right: bool = True
    match event_type:
        case "hello":
            needed: tuple[str, ...] = ("schema", "schema_version", "tool", "tool_version")
            is_right = all(_is_text(fields.get(name)) for name in needed)
            is_right = is_right and _is_absent_or(_is_text, fields, "contract")
        case "stage":
            is_right = _is_text(fields.get("stage"))
        case "progress":
            fraction: object = fields.get("fraction")
            amount: float | None = _amount(fraction)
            is_right = fraction is None or (amount is not None and amount <= 1)
        case "warning" | "error":
            is_right = _is_text(fields.get("code"))
            is_right = is_right and _is_absent_or(lambda value: isinstance(value, str), fields, "message")
            is_right = is_right and _is_absent_or(lambda value: isinstance(value, dict), fields, "details")
        case "cancelled":
            is_right = _is_absent_or(_is_text, fields, "reason")
    return is_right


def _end_of(event: ToolEvent) -> StreamEnd | None:
    match event.type:
        case "result":
            return Finished(event)
        case "error":
            details: object = event.fields.get("details")
            message: object = event.fields.get("message")
            return Failed(
                code=str(event.fields["code"]),
                message=message if isinstance(message, str) else "",
                details=details if isinstance(details, dict) else {},
            )
        case "cancelled":
            reason: object = event.fields.get("reason")
            return Cancelled(reason if isinstance(reason, str) else None)
    return None
