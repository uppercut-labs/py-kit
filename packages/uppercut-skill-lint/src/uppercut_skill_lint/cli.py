"""The skill-lint command."""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .checks import MAX_LINES, Settings, lint
from .report import Finding, Report

EPILOG: Final[str] = "Exit status: 0 nothing wrong, 1 something was found, 2 wrong use or no skill to check."


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    paths: list[Path] = field(default_factory=list)
    max_lines: int = MAX_LINES
    openai: bool = False
    skip: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)
    json: bool = False


def _parse(arguments: Sequence[str] | None) -> Options:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="skill-lint", description="Check folders of agent skills. It changes nothing.", epilog=EPILOG
    )
    parser.add_argument("paths", nargs="*", type=Path, metavar="PATH", help="a repository, a skills folder or one skill (default: here)")
    parser.add_argument(
        "--max-lines", type=int, default=MAX_LINES, metavar="N", help=f"SKILL.md must be shorter than this (default {MAX_LINES})"
    )
    parser.add_argument("--openai", action="store_true", help="every skill needs an agents/openai.yaml with its interface texts")
    parser.add_argument(
        "--skip", action="append", default=[], metavar="GLOB", help='paths to leave out, such as "*/template/*"; may be repeated'
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="RULE:GLOB",
        help='findings that are fine, such as "length:big/SKILL.md"; may be repeated',
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    return parser.parse_args(arguments, namespace=Options())


def _shown(path: Path) -> str:
    here: Path = Path.cwd().resolve()
    return path.relative_to(here).as_posix() if path.is_relative_to(here) else path.as_posix()


def _to_json(report: Report) -> str:
    found: list[dict[str, str]] = [
        {"rule": finding.rule, "file": _shown(finding.file), "message": finding.message} for finding in report.findings
    ]
    return json.dumps({"ok": report.is_clean, "skills": [_shown(path) for path in report.skills], "findings": found}, indent=2)


def _line(finding: Finding) -> str:
    return f"{_shown(finding.file)}: {finding.rule}: {finding.message}"


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command and return its exit status."""
    options: Options = _parse(arguments)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # A name that the terminal cannot show must not end the run halfway.
        sys.stdout.reconfigure(errors="backslashreplace")
    settings: Settings = Settings(
        max_lines=options.max_lines, is_openai_required=options.openai, skip=tuple(options.skip), allow=tuple(options.allow)
    )
    paths: list[Path] = options.paths or [Path()]
    try:
        report: Report = lint(paths, settings)
    except OSError as error:
        print(f"skill-lint: {error}", file=sys.stderr)
        return 2
    if report.empty:
        print(f"skill-lint: no SKILL.md under {', '.join(str(path) for path in report.empty)}", file=sys.stderr)
        return 2
    if options.json:
        print(_to_json(report))
    else:
        for finding in report.findings:
            print(_line(finding))
        count: str = f"{len(report.skills)} {'skill' if len(report.skills) == 1 else 'skills'}"
        print(f"{count}: {'nothing wrong' if report.is_clean else f'{len(report.findings)} found'}")
    return 0 if report.is_clean else 1
