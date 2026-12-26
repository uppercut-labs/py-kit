"""The planted-breaks command."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from datetime import datetime, timezone
from io import TextIOWrapper
from pathlib import Path
from types import FrameType
from typing import Final

from uppercut_planted_breaks.breaklist import DEFAULT_TIMEOUT_SECONDS, Break, BreakList, Check, ListError, read_break_list
from uppercut_planted_breaks.runner import CleanCheckError, Outcome, current_system, find_stale, run_breaks
from uppercut_planted_breaks.scratch import Project, ScratchError, find_project
from uppercut_planted_breaks.unrun import TEST_PATTERNS, UnrunError, UnrunReport, find_unrun_tests

DEFAULT_LIST: Final[Path] = Path("planted-breaks.toml")
EXIT_NOT_PROVEN: Final[int] = 1
EXIT_CANNOT_JUDGE: Final[int] = 2
EXIT_INTERRUPTED: Final[int] = 130


def main(arguments: list[str] | None = None) -> int:
    """Runs one command and returns its exit code: 0 proven, 1 not proven, 2 cannot judge, 130 interrupted."""
    options: argparse.Namespace = _parser().parse_args(arguments)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    _stop_on_signals()
    try:
        match options.command:
            case "run":
                return _run(options)
            case "check":
                return _check(options.list)
            case _:
                return _unrun(options)
    except (ListError, ScratchError, CleanCheckError, UnrunError) as error:
        print(f"planted-breaks: {error}", file=sys.stderr)
        return EXIT_CANNOT_JUDGE
    except KeyboardInterrupt:
        print("planted-breaks: stopped; the scratch copies are removed", file=sys.stderr)
        return EXIT_INTERRUPTED


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="planted-breaks",
        description="Prove that a check can fail. Everything happens in scratch copies; your files are never changed.",
        epilog="Exit codes: 0 proven, 1 not proven, 2 cannot judge (a bad list, a check that fails already, "
        "nothing to do), 130 stopped.",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)

    run: argparse.ArgumentParser = commands.add_parser("run", help="plant each break and require its check to fail")
    run.add_argument("list", nargs="?", type=Path, default=DEFAULT_LIST, help="the list (default: %(default)s)")
    run.add_argument("--only", action="append", default=[], metavar="NAME", help="only this break; repeat for more")
    run.add_argument("--jobs", type=_positive, default=1, metavar="N", help="breaks to run at once (default: 1)")
    run.add_argument("--json", type=Path, metavar="FILE", help="also write the outcomes here")
    _add_memory(run)

    check: argparse.ArgumentParser = commands.add_parser("check", help="only test that every break still applies")
    check.add_argument("list", nargs="?", type=Path, default=DEFAULT_LIST, help="the list (default: %(default)s)")

    unrun: argparse.ArgumentParser = commands.add_parser("unrun", help="find test files that a check never runs")
    unrun.add_argument("--root", type=Path, default=Path("."), metavar="DIR", help="the project (default: here)")
    unrun.add_argument(
        "--tests", action="append", default=[], metavar="GLOB", help="what a test file is called; repeat for more"
    )
    unrun.add_argument(
        "--except", action="append", default=[], metavar="GLOB=REASON", dest="exempt", help="files meant not to run"
    )
    unrun.add_argument("--link", action="append", default=[], metavar="DIR", help="ignored folder to link in")
    unrun.add_argument("--copy", action="append", default=[], metavar="DIR", help="ignored folder to copy in")
    unrun.add_argument("--timeout", type=_positive, default=int(DEFAULT_TIMEOUT_SECONDS), metavar="SECONDS")
    _add_memory(unrun)
    unrun.add_argument("check", nargs="+", metavar="-- COMMAND", help="the check, such as: -- npm test")
    return parser


def _add_memory(parser: argparse.ArgumentParser) -> None:
    if sys.platform == "win32":
        # There is no limit to set there, and an option that does nothing would say otherwise.
        parser.set_defaults(memory_mb=None)
        return
    parser.add_argument(
        "--memory-mb", type=_not_negative, metavar="MB", help="stop a check that uses more (default: half; 0: no limit)"
    )


def _positive(text: str) -> int:
    value: int = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _not_negative(text: str) -> int:
    value: int = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _run(options: argparse.Namespace) -> int:
    listed: BreakList = read_break_list(options.list)
    if options.only:
        names: set[str] = {planted.name for planted in listed.breaks}
        unknown: list[str] = [name for name in options.only if name not in names]
        if unknown:
            raise ListError(f"no break is called {', '.join(unknown)}")
        chosen: tuple[Break, ...] = tuple(planted for planted in listed.breaks if planted.name in options.only)
        listed = BreakList(listed.root, listed.link, listed.copy, chosen)
    outcomes: list[Outcome] = run_breaks(
        listed, jobs=options.jobs, memory_megabytes=options.memory_mb, report=_print_outcome
    )
    caught: int = sum(outcome.verdict == "caught" for outcome in outcomes)
    skipped: int = sum(outcome.verdict == "skipped" for outcome in outcomes)
    failed: int = len(outcomes) - caught - skipped
    if options.json is not None:
        _write_json(options.json, outcomes, passed=caught > 0 and failed == 0)
    print(f"{caught} caught, {failed} not proven, {skipped} skipped")
    if failed:
        return EXIT_NOT_PROVEN
    if caught == 0:
        raise ListError(f"no break in the list is for {current_system()}, so nothing was proven")
    return 0


def _check(path: Path) -> int:
    listed: BreakList = read_break_list(path)
    stale: list[Outcome] = find_stale(listed)
    for outcome in stale:
        _print_outcome(outcome)
    print(f"{len(listed.breaks) - len(stale)} of {len(listed.breaks)} breaks still apply")
    return EXIT_NOT_PROVEN if stale else 0


def _unrun(options: argparse.Namespace) -> int:
    exempt: dict[str, str] = {}
    for item in options.exempt:
        pattern, _, reason = item.partition("=")
        if not pattern or not reason.strip():
            raise UnrunError(f"--except {item}: write GLOB=REASON")
        exempt[pattern] = reason.strip()
    project: Project = find_project(options.root, tuple(options.link), tuple(options.copy))
    check: Check = Check(setup=(), command=tuple(options.check), env=(), timeout_seconds=float(options.timeout))
    report: UnrunReport = find_unrun_tests(
        project,
        check,
        patterns=tuple(options.tests) or TEST_PATTERNS,
        exempt=exempt,
        memory_megabytes=options.memory_mb,
    )
    for name in report.unrun:
        print(f"unrun    {name}")
    for name in report.ignored:
        print(f"ignored  {name} (it failed and the check still passed)")
    for name, reason in report.exempt:
        print(f"exempt   {name} ({reason})")
    print(
        f"{len(report.run)} run, {len(report.unrun)} unrun, {len(report.ignored)} ignored by: {' '.join(check.command)}"
    )
    return EXIT_NOT_PROVEN if report.unrun or report.ignored else 0


def _print_outcome(outcome: Outcome) -> None:
    print(f"{outcome.verdict:<12} {outcome.name}: {outcome.detail}", flush=True)


def _write_json(path: Path, outcomes: list[Outcome], *, passed: bool) -> None:
    record: dict[str, object] = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "system": current_system(),
        "passed": passed,
        "outcomes": [{"name": item.name, "verdict": item.verdict, "detail": item.detail} for item in outcomes],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _stop_on_signals() -> None:
    """Makes a plain kill or a closed terminal tidy up the way Ctrl+C does."""

    def interrupt(number: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    # SIGINT too, because a shell starts a background job with it ignored.
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, interrupt)
    else:
        signal.signal(signal.SIGHUP, interrupt)
