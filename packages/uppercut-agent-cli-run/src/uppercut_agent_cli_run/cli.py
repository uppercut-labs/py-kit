"""Command line: the prompt on stdin, the answer on stdout."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from io import TextIOWrapper
from pathlib import Path
from types import FrameType
from typing import Final, cast, get_args

from .environment import agent_environment
from .result import Access, AgentRun, CallRefused, CliName, RunStatus
from .run import run_agent

EXIT_CODES: Final[Mapping[RunStatus, int]] = {
    "finished": 0,
    "failed": 1,
    "rate-limited": 75,
    "timed-out": 124,
    "output-limit": 125,
    "not-started": 127,
    "cancelled": 130,
}
EXIT_REFUSED: Final[int] = 2


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="agent-cli-run",
        description="Run one headless turn of an agent CLI. The prompt is read from stdin.",
        epilog="Arguments after -- go to the CLI as they are.",
    )
    parser.add_argument("cli", choices=get_args(CliName))
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--timeout", required=True, type=float, metavar="SECONDS")
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path("."),
        help="folder the agent works in (default: this one)",
    )
    parser.add_argument("--access", choices=get_args(Access), default="read")
    parser.add_argument("--schema", type=Path, help="JSON Schema file that the answer has to fit")
    parser.add_argument("--resume", metavar="SESSION", help="continue this session")
    parser.add_argument(
        "--stream-file",
        type=Path,
        help="keep the CLI's JSON lines here; must not exist yet",
    )
    parser.add_argument("--ignore-user-settings", action="store_true", help="claude and codex only")
    parser.add_argument(
        "--keep-api-keys",
        action="store_true",
        help="let an API key in the environment pay",
    )
    parser.add_argument("--executable", type=Path, help="the CLI to use instead of the one on PATH")
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the whole result as JSON, not only the answer",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Returns the exit code: 0 finished, 1 failed, 2 refused, 75 rate limited, 124 timed out, 125 output limit,
    127 not started, 130 cancelled."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    given: list[str] = list(sys.argv[1:] if argv is None else argv)
    extra: list[str] = []
    if "--" in given:
        split: int = given.index("--")
        given, extra = given[:split], given[split + 1 :]
    options: argparse.Namespace = _parser().parse_args(given)
    cancel: threading.Event = threading.Event()

    def ask_to_stop(number: int, frame: FrameType | None) -> None:
        cancel.set()

    signal.signal(signal.SIGTERM, ask_to_stop)
    signal.signal(signal.SIGINT, ask_to_stop)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, ask_to_stop)
    # The agent is in a session of its own, so closing the terminal would end this program and leave the agent working.
    elif signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, ask_to_stop)
    cli: CliName = options.cli
    try:
        run: AgentRun = run_agent(
            cli,
            sys.stdin.read(),
            model=options.model,
            effort=options.effort,
            timeout_seconds=options.timeout,
            cwd=options.cwd,
            access=options.access,
            schema=None if options.schema is None else _read_schema(options.schema),
            resume=options.resume,
            ignore_user_settings=options.ignore_user_settings,
            env=agent_environment(cli, keep_api_keys=options.keep_api_keys),
            executable=options.executable,
            extra_args=extra,
            stream_path=options.stream_file,
            cancel=cancel,
        )
    except CallRefused as error:
        print(f"agent-cli-run: {error}", file=sys.stderr)
        return EXIT_REFUSED
    if options.json:
        print(json.dumps(as_json(run), indent=2))
    elif run.structured is not None:
        print(json.dumps(run.structured))
    elif run.text:
        print(run.text)
    for note in _notes(run):
        print(f"agent-cli-run: {note}", file=sys.stderr)
    return 1 if run.effort_ignored and run.status == "finished" else EXIT_CODES[run.status]


def as_json(run: AgentRun) -> dict[str, object]:
    """The result as plain JSON values, with `ok` and the added-up usage."""
    values: dict[str, object] = asdict(run)
    values["ok"] = run.ok
    values["usage"] = None if run.usage is None else asdict(run.usage)
    values["stream_path"] = None if run.stream_path is None else str(run.stream_path)
    resets_at: datetime | None = run.rate_limit_resets_at
    values["rate_limit_resets_at"] = None if resets_at is None else resets_at.isoformat()
    return values


def _notes(run: AgentRun) -> list[str]:
    notes: list[str] = []
    if run.error is not None:
        notes.append(f"{run.status}: {run.error}")
    if run.effort_ignored:
        notes.append(f"{run.cli} did not use effort {run.effort}")
    if run.denied_actions:
        notes.append(f"not allowed: {', '.join(run.denied_actions)}")
    return notes


def _read_schema(path: Path) -> Mapping[str, object]:
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CallRefused(f"Cannot read the schema {path}: {error}") from error
    if not isinstance(value, dict):
        raise CallRefused(f"The schema {path} is not a JSON object.")
    return cast("Mapping[str, object]", value)
