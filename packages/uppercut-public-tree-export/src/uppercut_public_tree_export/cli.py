"""The public-tree-export command."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path
from typing import Final

from uppercut_publish_scan import CutOffError, GitError, GitleaksError, NothingExaminedError, Repository, RulesError

from .config import CONFIG_NAME, Config, ConfigError, parse_config
from .export import ExportError, Request, Result, export
from .tree import NotPublishableError

SHOWN_PROBLEMS: Final[int] = 100


class Arguments(argparse.Namespace):
    """The command line, parsed."""

    out: Path | None
    check: bool
    repo: Path
    commit: str
    config: Path | None
    onto: Path | None
    words: Path | None
    message: str | None
    receipt: Path | None


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="public-tree-export",
        description="Build the public copy of one commit of a private repository, scan it and make one clean commit. Pushes nothing.",
        epilog="Exit code 0 means the copy is ready, 1 that it may not go out yet, 2 that the export could not run. After 1 or 2 nothing is at --out.",
    )
    goal: argparse._MutuallyExclusiveGroup = parser.add_mutually_exclusive_group(required=True)
    goal.add_argument("--out", type=Path, metavar="DIR", help="a new or empty folder outside the repository")
    goal.add_argument("--check", action="store_true", help="go through everything and keep nothing")
    parser.add_argument("--repo", type=Path, default=Path(), metavar="DIR", help="the private repository (default .)")
    parser.add_argument("--commit", default="HEAD", metavar="REV", help="the commit to export (default HEAD)")
    parser.add_argument("--config", type=Path, metavar="FILE", help=f"read the settings from this file on disk (default {CONFIG_NAME} as the commit holds it)")
    parser.add_argument("--onto", type=Path, metavar="DIR", help="a clone of the public repository; the copy becomes one more commit on its main branch")
    parser.add_argument("--words", type=Path, metavar="FILE", help="the private word list for publish-scan")
    parser.add_argument("--message", metavar="TEXT", help="the commit message, in place of the one in the settings")
    parser.add_argument("--receipt", type=Path, metavar="FILE", help="write what went where to this JSON file; it names internal files, so keep it private")
    return parser


def _settings(arguments: Arguments) -> tuple[Config, str | None]:
    if arguments.config is None:
        text: bytes = Repository(arguments.repo).git("show", f"{arguments.commit}:{CONFIG_NAME}")
        return parse_config(text.decode("utf-8")), CONFIG_NAME
    top: Path = Path(Repository(arguments.repo).git("rev-parse", "--show-toplevel").decode("utf-8").strip())
    file: Path = arguments.config.resolve()
    inside: str | None = file.relative_to(top.resolve()).as_posix() if file.is_relative_to(top.resolve()) else None
    return parse_config(file.read_text(encoding="utf-8")), inside


def _receipt(result: Result) -> dict[str, object]:
    return {
        "source_commit": result.source_commit,
        "public_commit": result.public_commit,
        "public_files": sorted(result.tree.files),
        "internal_files": {entry: list(files) for entry, files in result.tree.left_out.items()},
        "overlaid_files": list(result.tree.overlaid),
        "replacements": dict(result.tree.replaced),
        "scanned": {"files": result.scan.files, "commits": result.scan.commits, "allowed": result.scan.allowed},
    }


def _write_receipt(path: Path | None, result: Result) -> None:
    if path is None:
        return
    try:
        path.write_text(json.dumps(_receipt(result), indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        raise ExportError(f"the receipt cannot be written: {error}") from error


def _print(result: Result, arguments: Arguments) -> None:
    left_out: int = sum(len(files) for files in result.tree.left_out.values())
    print(f"{len(result.tree.files)} public files from {result.source_commit[:12]}, {left_out} left out")
    for entry, files in sorted(result.tree.left_out.items()):
        print(f"  left out: {entry}" + (f" ({len(files)})" if len(files) > 1 else ""))
    for path in result.tree.overlaid:
        print(f"  from the overlay: {path}")
    for path, count in sorted(result.tree.replaced.items()):
        print(f"  replaced: {path} ({count})")
    for note in (*result.tree.notes, *result.scan.notes):
        print(f"note: {note}")
    if result.public_commit is not None:
        print(f"public commit {result.public_commit[:12]}")
    print("ready; --check kept nothing" if arguments.out is None else f"ready in {arguments.out}; nothing was pushed")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    arguments: Arguments = _parser().parse_args(argv, namespace=Arguments())
    try:
        if arguments.receipt and arguments.out and arguments.receipt.resolve().is_relative_to(arguments.out.resolve()):
            raise ExportError("the receipt names internal files; keep it outside --out")
        if arguments.receipt and not arguments.receipt.absolute().parent.is_dir():
            raise ExportError(f"the receipt cannot be written: there is no folder {arguments.receipt.parent}")
        if arguments.receipt and arguments.receipt.is_dir():
            raise ExportError(f"the receipt cannot be written: {arguments.receipt} is a folder")
        config: Config
        config_path: str | None
        config, config_path = _settings(arguments)
        result: Result = export(
            Request(
                arguments.repo,
                arguments.commit,
                config,
                config_path,
                arguments.out,
                onto=arguments.onto,
                words=arguments.words,
                message=arguments.message,
            ),
            record=lambda made: _write_receipt(arguments.receipt, made),
        )
    except NotPublishableError as error:
        for problem in error.problems[:SHOWN_PROBLEMS]:
            print(f"  {problem}", file=sys.stderr)
        more: int = len(error.problems) - SHOWN_PROBLEMS
        print(f"public-tree-export: not ready, nothing was written{f' (and {more} more)' if more > 0 else ''}", file=sys.stderr)
        return 1
    except ConfigError as error:
        print(f"public-tree-export: {arguments.config or CONFIG_NAME}: {error}", file=sys.stderr)
        return 2
    except (ExportError, GitError, RulesError, GitleaksError, NothingExaminedError, CutOffError, OSError) as error:
        print(f"public-tree-export: {error}", file=sys.stderr)
        return 2
    _print(result, arguments)
    return 0


if __name__ == "__main__":
    sys.exit(main())
