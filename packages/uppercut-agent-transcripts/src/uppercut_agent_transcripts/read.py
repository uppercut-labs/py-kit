"""Reading a session file whole, or only what was added since the last time."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Final

from . import antigravity, claude, codex, cursor, grok
from ._json import object_at, object_on_line, text_at
from .events import Carry, Event, Message, SessionInfo, SessionTitle, Tool, Usage, UsageRecord
from .find import SessionFile, subagents_of

_READERS: Final[Mapping[Tool, Callable[[Mapping[str, object], Carry], tuple[list[Event], Carry]]]] = {
    "claude": claude.read_line,
    "codex": codex.read_line,
    "grok": grok.read_line,
    "cursor": cursor.read_line,
    "antigravity": antigravity.read_line,
}


@dataclass(frozen=True)
class Checkpoint:
    """How far a file has been read. `dataclasses.asdict` makes it JSON, and `Checkpoint.from_json` brings it back."""

    offset: int = 0
    carry: Carry = Carry()

    @staticmethod
    def from_json(value: Mapping[str, object]) -> Checkpoint:
        """Raises ValueError when `value` is not a saved checkpoint of this version."""
        offset: object = value.get("offset")
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("a checkpoint needs a whole number as offset")
        fresh: Carry = Carry()
        saved_carry: Mapping[str, object] = object_at(value, "carry")
        if saved_carry.keys() != vars(fresh).keys():
            raise ValueError("this checkpoint was saved by another version")
        carry: Carry = Carry(**saved_carry)  # type: ignore[arg-type]  # Checked by the next lines.
        for name, saved in vars(carry).items():
            expected: object = getattr(fresh, name)
            if not isinstance(saved, (str, type(None)) if expected is None else type(expected)):
                raise ValueError(f"the checkpoint's {name} has the wrong type")
        return Checkpoint(offset=offset, carry=carry)


@dataclass(frozen=True)
class NewEvents:
    events: tuple[Event, ...]
    checkpoint: Checkpoint
    restarted: bool
    """Earlier events are void: the file was read again from the start.

    That happens when it is shorter than it was, or when no line ends where the last reading stopped.
    """


@dataclass(frozen=True)
class Session:
    """One session file, read to its end."""

    tool: Tool
    path: Path
    session_id: str
    parent_id: str | None
    cwd: str | None
    title: str | None
    """The title the tool gave it, or else the first line the person typed."""
    started_at: datetime | None
    ended_at: datetime | None
    events: tuple[Event, ...]
    skipped_lines: int
    """Lines that are not a JSON object. One at the end is a line still being written."""

    @property
    def usage_by_model(self) -> dict[str, Usage]:
        return usage_by_model(self.events)


def read_events(lines: Iterable[bytes], tool: Tool, *, session_id: str | None = None) -> Iterator[Event]:
    """The events on `lines`, for a file that is not on this disk, such as one inside an archive.

    Give the `session_id` from a Codex file's name when there is one, so a fork is not taken for its parent.
    """
    carry: Carry = _start(tool, session_id)
    for line in lines:
        value: Mapping[str, object] | None = object_on_line(line)
        if value is not None:
            events, carry = _READERS[tool](value, carry)
            yield from events


def read_new(file: SessionFile, checkpoint: Checkpoint | None = None) -> NewEvents:
    """What was added to `file` since `checkpoint`. A last line that is still being written waits for next time."""
    with file.path.open("rb") as stream:
        restarted: bool = checkpoint is not None and not _line_ends_at(stream, checkpoint.offset)
        start: Checkpoint = (
            Checkpoint(carry=_start(file.tool, file.session_id)) if checkpoint is None or restarted else checkpoint
        )
        stream.seek(start.offset)
        added: bytes = stream.read()
    complete: bytes = added[: added.rfind(b"\n") + 1]
    carry: Carry = start.carry
    events: list[Event] = []
    for line in complete.split(b"\n"):
        value: Mapping[str, object] | None = object_on_line(line)
        if value is not None:
            found, carry = _READERS[file.tool](value, carry)
            events += found
    return NewEvents(tuple(events), Checkpoint(start.offset + len(complete), carry), restarted)


def read_session(file: SessionFile) -> Session:
    """The whole session. A file with nothing readable in it raises ValueError."""
    carry: Carry = _start(file.tool, file.session_id)
    events: list[Event] = []
    readable: int = 0
    skipped: int = 0
    with file.path.open("rb") as stream:
        for line in stream:
            value: Mapping[str, object] | None = object_on_line(line)
            if value is None:
                skipped += 1 if line.strip() else 0
                continue
            readable += 1
            found, carry = _READERS[file.tool](value, carry)
            events += found
    if readable == 0:
        raise ValueError(f"{file.path} holds no session")
    times: list[datetime] = [
        event.at for event in events if not isinstance(event, (SessionInfo, SessionTitle)) and event.at
    ]
    infos: list[SessionInfo] = [event for event in events if isinstance(event, SessionInfo)]
    folder, title = _grok_summary(file) if file.tool == "grok" else (None, None)
    return Session(
        tool=file.tool,
        path=file.path,
        session_id=file.session_id,
        parent_id=file.parent_id or next((info.parent_id for info in infos if info.parent_id), None),
        cwd=folder or next((info.cwd for info in infos if info.cwd), None),
        title=title or _title(events),
        started_at=min(times, default=None),
        ended_at=max(times, default=None),
        events=tuple(events),
        skipped_lines=skipped,
    )


def usage_by_model(events: Iterable[Event]) -> dict[str, Usage]:
    """Tokens per model, each response counted once.

    Pass the events of several sessions together to count a response once that a fork copied from its parent.
    """
    last: dict[str, UsageRecord] = {}
    for event in events:
        if isinstance(event, UsageRecord):
            last[event.record_id] = event
    totals: dict[str, Usage] = {}
    for record in last.values():
        totals[record.model] = totals.get(record.model, Usage()) + record.usage
    return totals


def usage_with_subagents(file: SessionFile, among: Sequence[SessionFile] | None = None) -> dict[str, Usage]:
    """Tokens per model for a session and every subagent below it. `among` is as for `subagents_of`."""
    events: list[Event] = list(read_session(file).events)
    if file.tool != "grok":  # Grok already adds its subagents to the turn that started them.
        for child in subagents_of(file, among):
            if _has_begun(child):
                events += read_session(child).events
    return usage_by_model(events)


def _line_ends_at(stream: BinaryIO, offset: int) -> bool:
    if offset == 0:
        return True
    stream.seek(offset - 1)
    return stream.read(1) == b"\n"


def _has_begun(file: SessionFile) -> bool:
    """False while the first line is still being written, as it is for a subagent that was started just now."""
    with file.path.open("rb") as stream:
        return stream.readline().endswith(b"\n")


def _start(tool: Tool, session_id: str | None) -> Carry:
    # Only a Codex file needs telling which session it is; the others say so on their first lines.
    return Carry(session_id=session_id) if tool == "codex" else Carry()


def _title(events: Sequence[Event]) -> str | None:
    given: list[str] = [event.title for event in events if isinstance(event, SessionTitle)]
    if given:
        return given[-1]
    for event in events:
        if isinstance(event, Message) and event.role == "user" and not event.injected and not event.inherited:
            return next((line.strip() for line in event.text.splitlines() if line.strip()), None)
    return None


def _grok_summary(file: SessionFile) -> tuple[str | None, str | None]:
    """Folder and title, which Grok keeps in a file beside the log."""
    try:
        summary: Mapping[str, object] | None = object_on_line(
            b" ".join((file.path.parent / "summary.json").read_bytes().splitlines())
        )
    except FileNotFoundError:
        return None, None
    if summary is None:
        return None, None
    return text_at(object_at(summary, "info"), "cwd"), text_at(summary, "generated_title")
