"""The tree-gate command."""

from __future__ import annotations

import argparse
import signal
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path
from types import FrameType
from typing import Literal

from .gate import SHORT, check_commit, say
from .push import HookState, check_push, hook_path, hook_state, install, parse_updates, uninstall
from .repository import GateError, Repository


class Arguments(argparse.Namespace):
    """The command line, parsed."""

    command: Literal["run", "pre-push", "install", "uninstall", "status"]
    revision: str
    base: str | None
    fresh: bool
    remote: str


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="tree-gate",
        description="Run the checks in gate.toml on a commit, in a clean checkout of it, not on what is on disk.",
        epilog="Exit code 0 means passed, 1 that a check failed, 2 that the checks could not run.",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)
    run: argparse.ArgumentParser = commands.add_parser("run", help="check one commit")
    run.add_argument("revision", nargs="?", default="HEAD", metavar="REV", help="the commit (default HEAD)")
    run.add_argument("--base", metavar="REV", help="leave out steps whose if_changed files are the same as in this commit")
    run.add_argument("--fresh", action="store_true", help="run again although it passed before")
    push: argparse.ArgumentParser = commands.add_parser("pre-push", help="the git hook; reads what git gives it")
    push.add_argument("remote", nargs="?", default="origin")
    push.add_argument("url", nargs="?")
    commands.add_parser("install", help="write the pre-push hook of this repository")
    commands.add_parser("uninstall", help="remove it")
    commands.add_parser("status", help="say whether the hook is there; exit 1 when it is not")
    return parser


def _run(repository: Repository, arguments: Arguments) -> int:
    commit: str | None = repository.commit(arguments.revision)
    if commit is None:
        raise GateError(f"{arguments.revision} is not a commit here")
    base: str | None = None
    if arguments.base is not None:
        base = repository.commit(arguments.base)
        if base is None:
            raise GateError(f"{arguments.base} is not a commit here")
    passed: bool = check_commit(repository, commit, base=base, fresh=arguments.fresh)
    say(f"tree-gate: {commit[:SHORT]} {'passed' if passed else 'FAILED'}")
    return 0 if passed else 1


def _terminated(number: int, _frame: FrameType | None) -> None:
    # Leaves through the normal way out, so that the running step is stopped and the checkout removed.
    raise SystemExit(128 + number)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    arguments: Arguments = _parser().parse_args(argv, namespace=Arguments())
    repository: Repository = Repository(Path())
    signal.signal(signal.SIGTERM, _terminated)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, _terminated)
    # The step is in a session of its own, so closing the terminal ends this program and not the step.
    elif signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, _terminated)
    try:
        match arguments.command:
            case "run":
                return _run(repository, arguments)
            case "pre-push":
                return 0 if check_push(repository, arguments.remote, parse_updates(sys.stdin)) else 1
            case "install":
                print(f"installed {install(repository)}")
            case "uninstall":
                removed: Path | None = uninstall(repository)
                print(f"removed {removed}" if removed else "there was no hook to remove")
            case "status":
                state: HookState = hook_state(hook_path(repository))
                print(f"{state}: {hook_path(repository)}")
                return 0 if state == "installed" else 1
    except GateError as error:
        say(f"tree-gate: {error}")
        return 2
    except KeyboardInterrupt:
        say("tree-gate: stopped")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
