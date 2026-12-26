"""actions-policy: check a repository's workflow files. It calls no network, unless told to ask GitHub."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path
from typing import Final

from .policy import RULES, Finding, Visibility, check_workflow

GH_TIMEOUT_SECONDS: Final[int] = 60


class UsageError(Exception):
    """The check could not run."""


def build_parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="actions-policy",
        description="Check GitHub Actions workflow files against the policy.",
        epilog="Exit codes: 0 every file keeps every rule, 1 a file breaks one, 2 nothing could be checked.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=[Path()],
        metavar="PATH",
        help="repositories or workflow files (default: .)",
    )
    parser.add_argument(
        "--visibility",
        choices=("public", "private", "ask"),
        help="whether the repository is public or private. ask runs gh in it, which needs a network",
    )
    parser.add_argument("--json", action="store_true", help="print the findings as JSON")
    parser.add_argument("--no-workflows-ok", action="store_true", help="a repository without workflow files passes")
    parser.add_argument("--rules", action="store_true", help="list the rules and stop")
    return parser


def find_workflows(path: Path) -> tuple[Path, ...]:
    """The workflow files of a repository, or the one file that was named."""
    if path.is_file():
        return (path,)
    if not path.is_dir():
        raise UsageError(f"there is no {path}")
    folder: Path = path / ".github" / "workflows"
    files: list[Path] = [file for pattern in ("*.yml", "*.yaml") for file in folder.glob(pattern) if file.is_file()]
    return tuple(sorted(files))


def ask_visibility(path: Path) -> Visibility:
    """What GitHub says about the repository that this folder is a checkout of. Internal counts as private."""
    folder: Path = path if path.is_dir() else path.parent
    command: list[str] = [shutil.which("gh") or "gh", "repo", "view", "--json", "visibility", "--jq", ".visibility"]
    try:
        answer: subprocess.CompletedProcess[str] = subprocess.run(
            command, cwd=folder, check=False, capture_output=True, encoding="utf-8", timeout=GH_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UsageError(f"could not run gh: {error}") from error
    visibility: str = answer.stdout.strip().lower()
    if answer.returncode != 0 or visibility not in ("public", "private", "internal"):
        raise UsageError(f"gh did not say whether {folder} is public or private: {answer.stderr.strip()}")
    return "public" if visibility == "public" else "private"


def check_paths(
    paths: Sequence[Path], visibility: str, may_be_empty: bool
) -> tuple[int, dict[Path, tuple[Finding, ...]]]:
    """How many files were checked, and what each one breaks."""
    findings: dict[Path, tuple[Finding, ...]] = {}
    for path in paths:
        files: tuple[Path, ...] = find_workflows(path)
        if not files and not may_be_empty:
            raise UsageError(f"{path} has no workflow files, so nothing was checked. --no-workflows-ok lets that pass")
        known: Visibility = "public" if visibility == "public" else "private"
        if files and visibility == "ask":
            known = ask_visibility(path)
        for file in files:
            try:
                findings[file] = check_workflow(file.read_text(encoding="utf-8"), known)
            except (OSError, UnicodeDecodeError) as error:
                raise UsageError(f"could not read {file}: {error}") from error
    return len(findings), findings


def main(arguments: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser: argparse.ArgumentParser = build_parser()
    options: argparse.Namespace = parser.parse_args(arguments)
    if options.rules:
        for rule, sentence in RULES.items():
            print(f"{rule}: {sentence}")
        return 0
    if options.visibility is None:
        parser.error("say --visibility public or --visibility private: the runner rules depend on it")
    try:
        count, findings = check_paths(options.paths, options.visibility, options.no_workflows_ok)
    except UsageError as error:
        print(f"actions-policy: {error}", file=sys.stderr)
        return 2
    broken: int = sum(len(found) for found in findings.values())
    if options.json:
        rows: list[dict[str, str | int]] = [
            {"file": file.as_posix(), "line": finding.line, "rule": finding.rule, "message": finding.message}
            for file, found in findings.items()
            for finding in found
        ]
        print(json.dumps({"checked": count, "findings": rows}, indent=2))
    else:
        for file, found in findings.items():
            for finding in found:
                print(f"{file.as_posix()}:{finding.line}: {finding.rule}: {finding.message}")
    print(f"checked {count} workflow file(s): {broken or 'no'} finding(s)", file=sys.stderr)
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
