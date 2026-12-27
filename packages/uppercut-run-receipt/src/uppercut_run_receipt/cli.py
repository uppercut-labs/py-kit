"""The run-receipt command."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from io import TextIOWrapper
from pathlib import Path
from typing import Final

from uppercut_run_receipt.receipt import Receipt, ReceiptError
from uppercut_run_receipt.verify import Verified, describe_source, verify_receipt
from uppercut_run_receipt.write import StartedRun, start_run

EXIT_PROBLEMS: Final[int] = 1
EXIT_CANNOT_JUDGE: Final[int] = 2
EXIT_INTERRUPTED: Final[int] = 130
SAID: Final[dict[str, str]] = {
    "missing": "is missing",
    "changed": "has changed since the run",
    "escapes": "leads out of the receipt's folder",
    "unlisted": "is not in the receipt",
    "failed": "did not pass",
    "not-clean": "is not a clean commit",
    "other-commit": "is not the commit asked for",
}


def main(arguments: list[str] | None = None) -> int:
    """Runs one command. record returns the exit code of what it ran; verify returns 0, or 1 with problems."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    options: argparse.Namespace = _parser().parse_args(arguments)
    try:
        return _record(options) if options.command == "record" else _verify(options)
    except ReceiptError as error:
        print(f"run-receipt: {error}", file=sys.stderr)
        return EXIT_CANNOT_JUDGE
    except KeyboardInterrupt:
        print("run-receipt: stopped, no receipt written", file=sys.stderr)
        return EXIT_INTERRUPTED


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="run-receipt",
        description="Write and verify a record of a run: the code, the tools and every file with its SHA-256.",
        epilog="Exit codes of verify: 0 true and passed, 1 not, 2 no readable receipt. record passes on the exit code "
        "of the command it ran, or 2 when it could not write a receipt.",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)
    record: argparse.ArgumentParser = commands.add_parser("record", help="run a command and write its receipt")
    record.add_argument("--run", required=True, metavar="NAME", help="what the run is, such as render or unit-tests")
    record.add_argument("--out", required=True, type=Path, metavar="FILE", help="the receipt")
    record.add_argument("--root", type=Path, default=Path("."), metavar="DIR", help="the project (default: here)")
    record.add_argument("--path", action="append", default=[], help="judge only this path clean or dirty; repeatable")
    record.add_argument("--input", action="append", default=[], metavar="PATH", help="file or folder it reads")
    record.add_argument("--output", action="append", default=[], metavar="PATH", help="file or folder it writes")
    record.add_argument(
        "--tool", action="append", default=[], metavar="NAME=COMMAND", help='such as "ffmpeg=ffmpeg -version"'
    )
    record.add_argument("run_command", nargs="+", metavar="-- COMMAND")
    verify: argparse.ArgumentParser = commands.add_parser("verify", help="check that a receipt is still true")
    verify.add_argument("file", type=Path)
    verify.add_argument("--strict", action="store_true", help="refuse files in its folder that it does not list")
    verify.add_argument("--require-clean", action="store_true", help="refuse a run on changed or unknown code")
    verify.add_argument("--commit", metavar="SHA", help="refuse a run on any other commit")
    verify.add_argument("--inputs", type=Path, metavar="ROOT", help="hash the inputs again too, in this project")
    return parser


def _split(command: str) -> list[str]:
    """Words as a shell reads them, except that on Windows a backslash is a part of a path."""
    lexer: shlex.shlex = shlex.shlex(command, posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if os.name == "nt":
        lexer.escape = ""
    return list(lexer)


def _record(options: argparse.Namespace) -> int:
    tools: dict[str, list[str]] = {}
    for item in options.tool:
        name, _, version_command = item.partition("=")
        if not name or not version_command:
            raise ReceiptError(f"--tool {item}: write NAME=COMMAND")
        tools[name] = _split(version_command)
    started: StartedRun = start_run(
        options.out,
        options.run,
        root=options.root,
        paths=options.path,
        command=options.run_command,
        tools=tools,
        inputs=options.input,
    )
    before: dict[Path, tuple[int, ...]] = _stamps(options.output)
    try:
        code: int = subprocess.run(options.run_command, check=False).returncode
    except OSError as error:
        raise ReceiptError(f"could not start {options.run_command[0]}: {error.strerror}") from error
    # A run that failed may have stopped before it wrote everything. One that passed has no such excuse.
    outputs: list[str] = [name for name in options.output if code == 0 or Path(name).exists()]
    after: dict[Path, tuple[int, ...]] = _stamps(outputs)
    if code == 0:
        empty: list[str] = [name for name in outputs if Path(name).is_dir() and not _stamps([name])]
        if empty:
            raise ReceiptError(f"{empty[0]} holds no file, so the run wrote nothing there")
    folder: Path = options.out.parent.resolve()
    # Left by an earlier run, or up to date already. The hash is right either way, but this run did not make the file.
    kept: list[str] = [os.path.relpath(path, folder) for path in sorted(after) if after[path] == before.get(path)]
    details: dict[str, object] = {"exitCode": code}
    if kept:
        details["notWritten"] = [Path(name).as_posix() for name in kept]
        more: str = f" and {len(kept) - 1} more" if len(kept) > 1 else ""
        print(f"run-receipt: this run did not write {kept[0]}{more}: there before it, unchanged", file=sys.stderr)
    receipt: Receipt = started.finish(passed=code == 0, outputs=outputs, details=details)
    print(f"run-receipt: wrote {options.out}, {_summary(receipt)}", file=sys.stderr)
    # A command ended by signal N has the code -N here; a shell says 128 + N.
    return code if code >= 0 else 128 - code


def _stamps(names: list[str]) -> dict[Path, tuple[int, ...]]:
    """Each file at or under the names, and what changes when it is written again, also by a copy that keeps times."""
    files: list[Path] = [
        file for name in names for file in (Path(name).rglob("*") if Path(name).is_dir() else [Path(name)])
    ]
    found: dict[Path, os.stat_result] = {file.resolve(): file.stat() for file in files if file.is_file()}
    return {path: (seen.st_ino, seen.st_size, seen.st_mtime_ns, seen.st_ctime_ns) for path, seen in found.items()}


def _verify(options: argparse.Namespace) -> int:
    verified: Verified = verify_receipt(
        options.file,
        strict=options.strict,
        require_clean=options.require_clean,
        commit=options.commit,
        inputs_root=options.inputs,
    )
    for problem in verified.problems:
        print(f"{problem.kind:<12} {problem.subject} {SAID[problem.kind]}")
    unchecked: int = len(verified.unchecked_inputs)
    note: str = f", inputs not checked: {unchecked}" if unchecked else ""
    print(f"{'NOT TRUE' if verified.problems else 'true'}: {_summary(verified.receipt)}{note}")
    return EXIT_PROBLEMS if verified.problems else 0


def _summary(receipt: Receipt) -> str:
    result: str = "passed" if receipt.passed else "failed"
    return f"{receipt.run} {result} on {describe_source(receipt)}, outputs: {len(receipt.outputs)}"
