"""The command line of each CLI, for one headless turn with JSON output."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .result import Access, CallRefused, CliName

COMMAND_NAMES: Final[Mapping[CliName, tuple[str, ...]]] = {
    "claude": ("claude",),
    "codex": ("codex",),
    "grok": ("grok", "cursor-agent"),
    "agy": ("agy",),
}

# Claude Code answers an unknown level with a warning and runs at its default, so a wrong one is refused here.
# Antigravity's levels come from its reference. Codex sends the level on and the service refuses a wrong one, and
# Grok refuses a level the model does not have, so neither needs a list that would go stale.
KNOWN_EFFORTS: Final[Mapping[CliName, frozenset[str]]] = {
    "claude": frozenset({"low", "medium", "high", "xhigh", "max"}),
    "agy": frozenset({"low", "medium", "high", "xhigh", "max"}),
}

# Flags the call already has a named argument for. Giving one again in extra_args would leave two answers.
OWNED_FLAGS: Final[Mapping[CliName, frozenset[str]]] = {
    "claude": frozenset(
        {
            "-p",
            "--print",
            "--model",
            "--effort",
            "--output-format",
            "--input-format",
            "--permission-mode",
            "--dangerously-skip-permissions",
            "--allow-dangerously-skip-permissions",
            "-r",
            "--resume",
            "--json-schema",
            "--safe-mode",
        }
    ),
    "codex": frozenset(
        {
            "-m",
            "--model",
            "--effort",
            "--json",
            "-s",
            "--sandbox",
            "--approve-for-me",
            "--dangerously-bypass-approvals-and-sandbox",
            "--output-schema",
            "-C",
            "--cd",
            "--ignore-user-config",
        }
    ),
    "grok": frozenset(
        {
            "-p",
            "--single",
            "--prompt-file",
            "--prompt-json",
            "-m",
            "--model",
            "--effort",
            "--reasoning-effort",
            "--output-format",
            "--permission-mode",
            "--always-approve",
            "--yolo",
            "--force",
            "-r",
            "--resume",
            "--json-schema",
            "--cwd",
        }
    ),
    "agy": frozenset(
        {
            "-p",
            "--print",
            "--prompt",
            "--model",
            "--effort",
            "--output-format",
            "--input-format",
            "--mode",
            "--dangerously-skip-permissions",
            "--conversation",
            "--json-schema",
            "--print-timeout",
        }
    ),
}

OWNED_CODEX_KEYS: Final[frozenset[str]] = frozenset(
    {"model", "model_reasoning_effort", "sandbox_mode", "approval_policy"}
)


@dataclass(frozen=True)
class Turn:
    """What one headless turn is asked to do."""

    prompt: str
    model: str
    effort: str
    access: Access
    cwd: Path
    timeout_seconds: float
    schema: Mapping[str, object] | None
    resume: str | None
    ignore_user_settings: bool
    extra_args: tuple[str, ...]


@dataclass(frozen=True)
class CommandLine:
    """Arguments after the program name, and what goes to its stdin."""

    args: tuple[str, ...]
    stdin: bytes


def check_turn(cli: CliName, turn: Turn) -> None:
    """Refuses a call that names no model, no effort or no limit, or that says the same thing twice."""
    for label, value in (("model", turn.model), ("effort", turn.effort)):
        if not value.strip():
            raise CallRefused(f"Name the {label}: every call says which {label} it runs with.")
        if value.startswith("-") or any(character.isspace() for character in value):
            raise CallRefused(f"{value!r} is not a {label} name.")
    known: frozenset[str] | None = KNOWN_EFFORTS.get(cli)
    if known is not None and turn.effort not in known:
        raise CallRefused(f"{cli} has no effort {turn.effort!r}; it takes {', '.join(sorted(known))}.")
    if not turn.prompt.strip():
        raise CallRefused("The prompt is empty.")
    if not math.isfinite(turn.timeout_seconds) or turn.timeout_seconds <= 0:
        raise CallRefused("timeout_seconds must be a positive number of seconds.")
    if turn.resume is not None and (not turn.resume or turn.resume.startswith("-")):
        raise CallRefused(f"{turn.resume!r} is not a session id.")
    if turn.ignore_user_settings and cli in ("grok", "agy"):
        raise CallRefused(f"{cli} has no switch that leaves the user's settings out.")
    _check_extra_args(cli, turn.extra_args)


def _check_extra_args(cli: CliName, extra_args: Sequence[str]) -> None:
    previous: str = ""
    for argument in extra_args:
        flag: str = argument.split("=", 1)[0]
        if argument.startswith("-") and flag in OWNED_FLAGS[cli]:
            raise CallRefused(f"{flag} has its own argument in the call; leave it out of extra_args.")
        setting: str | None = None
        if previous in ("-c", "--config"):
            setting = argument
        elif flag == "--config" and "=" in argument:
            setting = argument.split("=", 1)[1]
        elif argument.startswith("-c") and not argument.startswith("--"):
            setting = argument[2:].lstrip("=")
        if cli == "codex" and setting is not None and setting.split("=", 1)[0].strip() in OWNED_CODEX_KEYS:
            raise CallRefused(f"{setting.split('=', 1)[0].strip()} has its own argument in the call.")
        previous = argument


def command_line(cli: CliName, turn: Turn, scratch: Path) -> CommandLine:
    """The arguments and stdin for `turn`. A schema file, where the CLI wants one, is written to `scratch`."""
    check_turn(cli, turn)
    return _BUILDERS[cli](turn, scratch)


def _claude(turn: Turn, scratch: Path) -> CommandLine:
    args: list[str] = ["-p", "--model", turn.model, "--effort", turn.effort]
    args += ["--output-format", "stream-json", "--verbose"]
    modes: Mapping[Access, tuple[str, ...]] = {
        "read": ("--permission-mode", "dontAsk"),
        "edit": ("--permission-mode", "acceptEdits"),
        "skip-permission-checks": ("--dangerously-skip-permissions",),
    }
    args += modes[turn.access]
    if turn.ignore_user_settings:
        args += ["--safe-mode", "--strict-mcp-config"]
    if turn.resume is not None:
        args += ["--resume", turn.resume]
    if turn.schema is not None:
        args += ["--json-schema", json.dumps(turn.schema)]
    # The prompt goes on stdin: options that take several values would swallow it as an argument.
    return CommandLine(args=(*args, *turn.extra_args), stdin=turn.prompt.encode("utf-8"))


def _codex(turn: Turn, scratch: Path) -> CommandLine:
    args: list[str] = ["exec"]
    if turn.resume is not None:
        args.append("resume")
    # Older releases have no --effort; every release so far takes the setting.
    args += [
        "--model",
        turn.model,
        "-c",
        f"model_reasoning_effort={turn.effort}",
        "--json",
    ]
    sandboxes: Mapping[Access, str | None] = {
        "read": "read-only",
        "edit": "workspace-write",
        "skip-permission-checks": None,
    }
    sandbox: str | None = sandboxes[turn.access]
    if sandbox is None:
        args.append("--dangerously-bypass-approvals-and-sandbox")
    else:
        # `exec resume` has no --sandbox flag, so both forms use the setting.
        args += ["-c", f"sandbox_mode={sandbox}", "-c", "approval_policy=never"]
    if turn.ignore_user_settings:
        args.append("--ignore-user-config")
    if turn.schema is not None:
        args += ["--output-schema", str(_write_schema(turn.schema, scratch))]
    args += turn.extra_args
    if turn.resume is not None:
        # The id comes first of the two positionals; the dash sends Codex to stdin for the prompt.
        args += ["--", turn.resume, "-"]
    return CommandLine(args=tuple(args), stdin=turn.prompt.encode("utf-8"))


def _grok(turn: Turn, scratch: Path) -> CommandLine:
    args: list[str] = ["--model", turn.model, "--effort", turn.effort]
    args += ["--output-format", "streaming-messages-json", "--no-auto-update"]
    modes: Mapping[Access, tuple[str, ...]] = {
        "read": ("--permission-mode", "dontAsk"),
        "edit": ("--permission-mode", "acceptEdits"),
        "skip-permission-checks": ("--always-approve",),
    }
    args += modes[turn.access]
    if turn.resume is not None:
        args += ["--resume", turn.resume]
    if turn.schema is not None:
        args += ["--json-schema", json.dumps(turn.schema)]
    # A bare -p at the end reads the prompt from stdin.
    return CommandLine(args=(*args, *turn.extra_args, "-p"), stdin=turn.prompt.encode("utf-8"))


def _agy(turn: Turn, scratch: Path) -> CommandLine:
    args: list[str] = ["--model", turn.model, "--effort", turn.effort]
    args += ["--input-format", "stream-json", "--output-format", "stream-json"]
    # Older releases stop a turn after five minutes unless told otherwise.
    args += ["--print-timeout", f"{math.ceil(turn.timeout_seconds)}s"]
    # It works in a scratch workspace of its own, so the folder has to be named.
    args += ["--add-dir", str(turn.cwd)]
    modes: Mapping[Access, tuple[str, ...]] = {
        "read": ("--mode", "plan", "--sandbox"),
        "edit": ("--mode", "accept-edits", "--sandbox"),
        "skip-permission-checks": ("--dangerously-skip-permissions",),
    }
    args += modes[turn.access]
    if turn.resume is not None:
        args += ["--conversation", turn.resume]
    if turn.schema is not None:
        args += ["--json-schema", str(_write_schema(turn.schema, scratch))]
    event: Mapping[str, object] = {"event": "user", "message": {"content": turn.prompt}}
    return CommandLine(args=(*args, *turn.extra_args), stdin=(json.dumps(event) + "\n").encode("utf-8"))


def _write_schema(schema: Mapping[str, object], scratch: Path) -> Path:
    path: Path = scratch / "schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    return path


_BUILDERS: Final[Mapping[CliName, Callable[[Turn, Path], CommandLine]]] = {
    "claude": _claude,
    "codex": _codex,
    "grok": _grok,
    "agy": _agy,
}
