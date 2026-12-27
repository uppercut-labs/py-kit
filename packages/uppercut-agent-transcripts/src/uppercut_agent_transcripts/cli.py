"""Command line: list sessions, and add up what one used."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

from .events import Tool, ToolCall, Usage
from .find import TOOLS, SessionFile, find_sessions, session_file, subagents_of
from .read import Session, read_session, usage_with_subagents

MAX_DAYS: Final[int] = 100_000


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="agent-transcripts", description="Read the session files that agent CLIs write. Prints JSON."
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)
    listing: argparse.ArgumentParser = commands.add_parser("list", help="one line of JSON per session, newest first")
    listing.add_argument("--tool", choices=TOOLS, action="append", help="only this tool (repeatable)")
    listing.add_argument("--days", type=_days, default=7, help="written to in the last DAYS days (default 7)")
    usage: argparse.ArgumentParser = commands.add_parser("usage", help="tokens per model, subagents included")
    usage.add_argument("path", type=Path)
    usage.add_argument("--tool", choices=TOOLS, required=True)
    return parser


def _days(text: str) -> float:
    days: float = float(text)
    if not 0 < days <= MAX_DAYS:  # Also refuses NaN.
        raise argparse.ArgumentTypeError(f"must be above 0 and at most {MAX_DAYS}, not {text}")
    return days


def main(argv: Sequence[str] | None = None) -> int:
    """Returns 0, or 1 when there was nothing to read."""
    options: argparse.Namespace = _parser().parse_args(argv)
    try:
        if options.command == "list":
            return _list(options.tool or TOOLS, options.days)
        print(json.dumps(_usage_report(session_file(options.path, options.tool)), indent=2))
    except (OSError, ValueError) as error:
        print(f"agent-transcripts: {error}", file=sys.stderr)
        return 1
    return 0


def _list(tools: Sequence[Tool], days: float) -> int:
    files: list[SessionFile] = find_sessions(tools, since=datetime.now(timezone.utc) - timedelta(days=days))
    for file in files:
        print(json.dumps({**asdict(file), "path": str(file.path), "modified_at": file.modified_at.isoformat()}))
    if not files:
        print(f"agent-transcripts: no session in the last {days:g} days", file=sys.stderr)
    return 0 if files else 1


def _usage_report(file: SessionFile) -> dict[str, object]:
    session: Session = read_session(file)
    if not session.events:
        raise ValueError(f"nothing in {file.path} reads as a session of {file.tool}")
    children: list[SessionFile] = subagents_of(file)
    by_model: dict[str, Usage] = usage_with_subagents(file, children)
    return {
        "session_id": session.session_id,
        "title": session.title,
        "started_at": None if session.started_at is None else session.started_at.isoformat(),
        "ended_at": None if session.ended_at is None else session.ended_at.isoformat(),
        "tool_calls": sum(isinstance(event, ToolCall) for event in session.events),
        "subagents": len(children),
        "usage_by_model": {model: asdict(usage) for model, usage in by_model.items()},
    }
