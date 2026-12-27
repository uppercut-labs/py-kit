"""One headless turn, from the call to the result."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Final

from ._json import object_on_line
from .command import COMMAND_NAMES, CommandLine, Turn, command_line
from .environment import agent_environment
from .process import ProcessOutcome, run_process
from .result import (
    Access,
    AgentRun,
    CallRefused,
    CliName,
    RunStatus,
    StreamReading,
    Usage,
)
from .stream import RATE_LIMIT_TEXT, UNNAMED_MODEL, read_stream

EFFORT_DROPPED: Final[re.Pattern[str]] = re.compile(r"unknown --effort value|ignoring --effort", re.IGNORECASE)
PERMISSION_NOTE: Final[re.Pattern[str]] = re.compile(r"^permission required: (.+) was not run\b", re.MULTILINE)
SCRIPT_UNSAFE: Final[re.Pattern[str]] = re.compile(r'["&|<>^%!()\r\n]')


def run_agent(
    cli: CliName,
    prompt: str,
    *,
    model: str,
    effort: str,
    timeout_seconds: float,
    cwd: Path | str = ".",
    access: Access = "read",
    schema: Mapping[str, object] | None = None,
    resume: str | None = None,
    ignore_user_settings: bool = False,
    env: Mapping[str, str] | None = None,
    executable: Path | str | None = None,
    wrapper: Sequence[str] = (),
    extra_args: Sequence[str] = (),
    stream_path: Path | str | None = None,
    on_event: Callable[[Mapping[str, object]], None] | None = None,
    cancel: threading.Event | None = None,
    grace_seconds: float = 15,
    max_output_bytes: int = 100_000_000,
) -> AgentRun:
    """Runs one turn and says how it ended. A run that fails is a result; a call that is wrong raises CallRefused.

    `access` is what the agent may do with nobody there to approve it: "read" and "edit" use the CLI's own permission
    checks, and only "skip-permission-checks" turns them off. `env` replaces the child's environment as given; the
    default is `agent_environment(cli)`. `wrapper` goes in front of the command, for `nice` or `sandbox-exec`.
    `on_event` gets each JSON line as it arrives, on another thread; when it raises, the run is stopped and the
    exception reaches the caller.
    """
    folder: Path = Path(cwd).resolve()
    if not folder.is_dir():
        raise CallRefused(f"{folder} is not a folder.")
    turn: Turn = Turn(
        prompt=prompt,
        model=model,
        effort=effort,
        access=access,
        cwd=folder,
        timeout_seconds=timeout_seconds,
        schema=schema,
        resume=resume,
        ignore_user_settings=ignore_user_settings,
        extra_args=tuple(extra_args),
    )
    child_env: Mapping[str, str] = agent_environment(cli) if env is None else env
    stream_file: Path | None = None if stream_path is None else Path(stream_path).resolve()
    started: float = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="agent-cli-run-") as scratch:
        command: CommandLine = command_line(cli, turn, Path(scratch))
        program: str | None = find_program(cli, child_env, executable)
        argv: tuple[str, ...] = (
            *wrapper,
            program or COMMAND_NAMES[cli][0],
            *command.args,
        )
        if program is None:
            return _not_started(
                cli,
                turn,
                argv,
                f"{cli} is not installed, or not on the PATH this run gets",
                started,
            )
        _check_command_script(program, command.args)
        try:
            with nullcontext() if stream_file is None else stream_file.open("xb") as saved:
                outcome: ProcessOutcome = run_process(
                    argv,
                    cwd=folder,
                    env=child_env,
                    stdin=command.stdin,
                    timeout_seconds=timeout_seconds,
                    grace_seconds=grace_seconds,
                    max_output_bytes=max_output_bytes,
                    cancel=cancel,
                    on_line=None if on_event is None else _event_reader(on_event),
                    stream_file=saved,
                )
        except FileExistsError as error:
            raise CallRefused(f"{stream_file} exists; every run gets a stream file of its own.") from error
        except OSError as error:
            if error.filename is not None and stream_file is not None and str(error.filename) == str(stream_file):
                raise CallRefused(f"Cannot write {stream_file}: {error.strerror}.") from error
            if stream_file is not None:
                # Made for this run and still empty. Left there, it would refuse the next try.
                stream_file.unlink(missing_ok=True)
            return _not_started(
                cli,
                turn,
                argv,
                f"{argv[0]} did not start: {error.strerror or error}",
                started,
            )
    return _result(cli, turn, argv, outcome, stream_file, time.monotonic() - started)


def find_program(cli: CliName, env: Mapping[str, str], executable: Path | str | None = None) -> str | None:
    """Full path of the CLI on the PATH that the run gets, or of `executable`, or None."""
    names: tuple[str, ...] = COMMAND_NAMES[cli] if executable is None else (str(executable),)
    for name in names:
        found: str | None = shutil.which(name, path=env.get("PATH", os.defpath))
        if found is not None:
            return str(Path(found).absolute())
    return None


def _check_command_script(program: str, args: Sequence[str]) -> None:
    """Windows runs a .cmd launcher through cmd.exe, which reads quotes and symbols in arguments again."""
    if Path(program).suffix.lower() not in (".cmd", ".bat"):
        return
    if any(SCRIPT_UNSAFE.search(argument) for argument in args):
        raise CallRefused(
            f"{program} is a command script, and cmd.exe would misread these arguments. "
            "Pass the CLI's .exe as executable."
        )


def _event_reader(
    on_event: Callable[[Mapping[str, object]], None],
) -> Callable[[str], None]:
    def hand_over(line: str) -> None:
        event: Mapping[str, object] | None = object_on_line(line)
        if event is not None:
            on_event(event)

    return hand_over


def _result(
    cli: CliName,
    turn: Turn,
    argv: tuple[str, ...],
    outcome: ProcessOutcome,
    stream_file: Path | None,
    duration_seconds: float,
) -> AgentRun:
    stderr: str = outcome.stderr.decode("utf-8", "replace")
    reading: StreamReading = read_stream(
        cli, outcome.stdout.decode("utf-8", "replace"), resumed=turn.resume is not None
    )
    notes: tuple[str, ...] = tuple(PERMISSION_NOTE.findall(stderr))
    if notes and not reading.denied_actions:
        reading = replace(reading, denied_actions=notes)
    status, error = _judge(turn, reading, outcome, stderr)
    usage: dict[str, Usage] = {
        turn.model if name == UNNAMED_MODEL else name: counts for name, counts in reading.usage_by_model.items()
    }
    return AgentRun(
        cli=cli,
        model=turn.model,
        effort=turn.effort,
        status=status,
        text=reading.text,
        earlier_answers=reading.earlier_answers,
        structured=reading.structured if turn.schema is not None else None,
        error=error,
        effort_ignored=EFFORT_DROPPED.search(stderr) is not None,
        denied_actions=reading.denied_actions,
        usage_by_model=usage,
        usage_covers=reading.usage_covers,
        cost_usd=reading.cost_usd,
        turns=reading.turns,
        session_id=reading.session_id,
        rate_limit_resets_at=reading.rate_limit_resets_at,
        exit_code=outcome.exit_code,
        duration_seconds=duration_seconds,
        stderr=stderr,
        argv=argv,
        stream_path=stream_file,
    )


def _judge(turn: Turn, reading: StreamReading, outcome: ProcessOutcome, stderr: str) -> tuple[RunStatus, str | None]:
    """How the run ended. An exit code of 0 is not enough: the CLI must also have written its closing line."""
    if outcome.stop_reason is not None:
        reasons: Mapping[str, str] = {
            "timed-out": f"stopped after {turn.timeout_seconds:g} seconds",
            "cancelled": "cancelled by the caller",
            "output-limit": "stopped: more output than max_output_bytes",
        }
        return outcome.stop_reason, reasons[outcome.stop_reason]
    if reading.error is not None:
        blocked: str = f"; not allowed: {', '.join(reading.denied_actions)}" if reading.denied_actions else ""
        return ("rate-limited" if reading.rate_limited else "failed"), reading.error + blocked
    if not reading.completed or outcome.exit_code != 0:
        last_line: str = next((line for line in reversed(stderr.splitlines()) if line.strip()), "")
        cause: str = f": {last_line.strip()}" if last_line else ""
        limited: bool = RATE_LIMIT_TEXT.search(last_line) is not None
        message: str = f"exit code {outcome.exit_code} without a finished turn{cause}"
        return ("rate-limited" if limited else "failed"), message
    if turn.schema is not None and reading.structured is None:
        return "failed", "the answer does not fit the schema"
    if not reading.text and reading.structured is None:
        return "failed", "the run finished without an answer"
    return "finished", None


def _not_started(cli: CliName, turn: Turn, argv: tuple[str, ...], error: str, started: float) -> AgentRun:
    return AgentRun(
        cli=cli,
        model=turn.model,
        effort=turn.effort,
        status="not-started",
        text="",
        earlier_answers=(),
        structured=None,
        error=error,
        effort_ignored=False,
        denied_actions=(),
        usage_by_model={},
        usage_covers=None,
        cost_usd=None,
        turns=None,
        session_id=None,
        rate_limit_resets_at=None,
        exit_code=None,
        duration_seconds=time.monotonic() - started,
        stderr="",
        argv=argv,
        stream_path=None,
    )
