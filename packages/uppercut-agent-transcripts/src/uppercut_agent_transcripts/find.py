"""Where each tool keeps its session files."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, TypeAlias, get_args

from . import codex
from ._json import object_on_line, text_at
from .events import Carry, SessionInfo, Tool

TOOLS: Final[tuple[Tool, ...]] = get_args(Tool)
CODEX_ID: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
HOME_VARIABLES: Final[Mapping[Tool, tuple[str, str]]] = {
    "claude": ("CLAUDE_CONFIG_DIR", ".claude"),
    "codex": ("CODEX_HOME", ".codex"),
    "grok": ("GROK_HOME", ".grok"),
    "cursor": ("", ".cursor"),
    "antigravity": ("", ".gemini"),
}


@dataclass(frozen=True)
class SessionFile:
    """One session on disk."""

    tool: Tool
    path: Path
    session_id: str
    parent_id: str | None
    """The session that started this one, for a subagent or a fork."""
    modified_at: datetime


def find_sessions(
    tools: Iterable[Tool] = TOOLS, *, home: Path | None = None, since: datetime | None = None
) -> list[SessionFile]:
    """Every session file of `tools`, newest first. A tool that was never used here adds nothing.

    Without `home` it looks where the tools themselves would: under the user's home folder, or where
    CLAUDE_CONFIG_DIR, CODEX_HOME and GROK_HOME point. `since` leaves out files not written to after that time.
    """
    if since is not None and since.tzinfo is None:
        raise ValueError("since needs a time zone")
    found: list[SessionFile] = []
    for tool in tools:
        root: Path = _root(tool, home)
        for path, session_id, parent_id in _FINDERS[tool](root):
            try:
                modified_at: datetime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            except FileNotFoundError:
                continue  # Removed while we were looking.
            if since is None or modified_at >= since:
                found.append(SessionFile(tool, path, session_id, parent_id, modified_at))
    return sorted(found, key=lambda file: file.modified_at, reverse=True)


def session_file(path: Path, tool: Tool) -> SessionFile:
    """The session file at `path`, with its ids read from where it lies and, for Codex, from its first line."""
    resolved: Path = path.resolve()
    modified_at: datetime = datetime.fromtimestamp(resolved.stat().st_mtime, tz=timezone.utc)
    session_id, parent_id = _IDENTIFIERS[tool](resolved)
    return SessionFile(tool, resolved, session_id, parent_id, modified_at)


def subagents_of(parent: SessionFile, among: Sequence[SessionFile] | None = None) -> list[SessionFile]:
    """The sessions that `parent` started, and those that they started, oldest first.

    `among` is the list to look in. Without it the tool's own folder is searched, which for Codex means opening
    every session file there, so pass the list when asking about several sessions.
    """
    pool: Sequence[SessionFile] = _neighbours(parent) if among is None else among
    children: dict[str, list[SessionFile]] = {}
    for file in pool:
        if file.tool == parent.tool and file.parent_id is not None:
            children.setdefault(file.parent_id, []).append(file)
    found: dict[Path, SessionFile] = {}
    waiting: list[SessionFile] = list(children.get(parent.session_id, []))
    while waiting:
        file = waiting.pop()
        if file.path not in found:
            found[file.path] = file
            waiting.extend(children.get(file.session_id, []))
    return sorted(found.values(), key=lambda file: file.modified_at)


def _neighbours(parent: SessionFile) -> list[SessionFile]:
    folders: Mapping[Tool, tuple[str, ...]] = {
        "claude": ("projects",),
        "codex": ("sessions", "archived_sessions"),
        "grok": ("sessions",),
        "cursor": ("projects",),
        "antigravity": (),
    }
    for folder in parent.path.parents:
        if folder.name in folders[parent.tool]:
            return [
                session_file(path, parent.tool) for path, _, _ in _FINDERS[parent.tool](folder.parent) if path.is_file()
            ]
    return []


def _root(tool: Tool, home: Path | None) -> Path:
    variable, folder = HOME_VARIABLES[tool]
    if home is not None:
        return home / folder
    moved: str | None = os.environ.get(variable) if variable else None
    return Path(moved) if moved else Path.home() / folder


Found: TypeAlias = Iterator[tuple[Path, str, str | None]]


def _claude(root: Path) -> Found:
    for path in (*root.glob("projects/*/*.jsonl"), *root.glob("projects/*/*/subagents/**/agent-*.jsonl")):
        try:
            yield (path, *_claude_ids(path))
        except FileNotFoundError:
            continue  # Removed while we were looking.


def _claude_ids(path: Path) -> tuple[str, str | None]:
    session_id, parent_id = _ids_by_folder(path)
    if parent_id is None and session_id.startswith("agent-"):
        # Older releases put a subagent beside the session that started it, which only its lines name.
        with path.open("rb") as file:
            parent_id = text_at(object_on_line(file.readline()) or {}, "sessionId")
    return session_id, parent_id


def _ids_by_folder(path: Path) -> tuple[str, str | None]:
    parent_id: str | None = None
    for folder in path.parents:
        if folder.name == "projects":
            break  # What the folders above are called says nothing about the session.
        if folder.name == "subagents":
            parent_id = folder.parent.name
    return path.stem, parent_id


def _codex(root: Path) -> Found:
    for path in (*root.glob("sessions/**/rollout-*.jsonl"), *root.glob("archived_sessions/rollout-*.jsonl")):
        try:
            yield (path, *_codex_ids(path))
        except FileNotFoundError:
            continue  # Moved to the archive, or removed, while we were looking.


def _codex_ids(path: Path) -> tuple[str, str | None]:
    named: re.Match[str] | None = CODEX_ID.search(path.stem)
    session_id: str | None = named.group(0) if named else None
    with path.open("rb") as file:
        first: Mapping[str, object] | None = object_on_line(file.readline())
    if first is not None:
        events, _ = codex.read_line(first, Carry(session_id=session_id))
        for event in events:
            if isinstance(event, SessionInfo):
                return event.session_id, event.parent_id
    return session_id or path.stem, None


def _grok(root: Path) -> Found:
    parents: dict[str, str] = {
        child.name: child.parent.parent.name for child in root.glob("sessions/*/*/subagents/*") if child.is_dir()
    }
    for path in root.glob("sessions/*/*/updates.jsonl"):
        yield path, path.parent.name, parents.get(path.parent.name)


def _grok_ids(path: Path) -> tuple[str, str | None]:
    for child in path.parent.parent.glob(f"*/subagents/{path.parent.name}"):
        return path.parent.name, child.parent.parent.name
    return path.parent.name, None


def _cursor(root: Path) -> Found:
    for path in root.glob("projects/*/agent-transcripts/**/*.jsonl"):
        yield (path, *_ids_by_folder(path))


def _antigravity(root: Path) -> Found:
    for logs in root.glob("antigravity*/brain/*/.system_generated/logs"):
        # transcript.jsonl is a shorter copy of the same steps.
        for name in ("transcript_full.jsonl", "transcript.jsonl"):
            if (logs / name).is_file():
                yield (logs / name, *_antigravity_ids(logs / name))
                break


def _antigravity_ids(path: Path) -> tuple[str, str | None]:
    in_place: bool = path.parent.parent.name == ".system_generated"
    return path.parents[2].name if in_place else path.stem, None


_FINDERS: Final[Mapping[Tool, Callable[[Path], Found]]] = {
    "claude": _claude,
    "codex": _codex,
    "grok": _grok,
    "cursor": _cursor,
    "antigravity": _antigravity,
}
_IDENTIFIERS: Final[Mapping[Tool, Callable[[Path], tuple[str, str | None]]]] = {
    "claude": _claude_ids,
    "codex": _codex_ids,
    "grok": _grok_ids,
    "cursor": _ids_by_folder,
    "antigravity": _antigravity_ids,
}
