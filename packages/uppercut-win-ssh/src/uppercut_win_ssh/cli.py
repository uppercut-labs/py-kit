"""The win-ssh command."""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from io import TextIOWrapper
from pathlib import Path
from typing import Final, cast

from uppercut_win_ssh import Result, Shell, TimedOut, WinSshError, run_script

USAGE_CODE: Final[int] = 2
TIMED_OUT_CODE: Final[int] = 124
LOST_CODE: Final[int] = 255
DESCRIPTION: Final[str] = """\
Run PowerShell or cmd on a Windows machine over ssh.

  win-ssh HOST -c 'Get-ChildItem "C:\\Program Files"'
  win-ssh HOST -f deploy.ps1 --arg Version=1.2.0 --switch Force
  win-ssh HOST <<'PS'
  Get-Process | Sort-Object CPU -Descending | Select-Object -First 5
  PS
"""
EPILOG: Final[str] = """\
The exit code is the script's: what it passes to exit, or how its last command ended. 1 is also an error nobody caught.
win-ssh's own codes: 2 wrong usage, 124 no answer in time, 255 the script did not start or its end is not known. The last
line on standard error says which.
"""


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="win-ssh", description=DESCRIPTION, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("host", help="ssh alias or user@address")
    source: argparse._MutuallyExclusiveGroup = parser.add_mutually_exclusive_group()
    source.add_argument("-c", "--command", help="the script itself")
    source.add_argument(
        "-f", "--file", type=Path, help="a script file; without -c or -f it is read from standard input"
    )
    parser.add_argument(
        "--arg", action="append", default=[], metavar="NAME=VALUE", help="a named parameter of the script"
    )
    parser.add_argument("--switch", action="append", default=[], metavar="NAME", help="a switch parameter, turned on")
    parser.add_argument(
        "--stdin", type=Path, metavar="FILE", help="data for the script, in $WinSshStdin; - is standard input"
    )
    parser.add_argument("--shell", choices=["pwsh", "powershell", "cmd"], default="pwsh", help="default: pwsh")
    parser.add_argument("--timeout", type=float, default=600, metavar="SECONDS", help="default: 600")
    parser.add_argument(
        "--ssh", default=os.environ.get("WIN_SSH", "ssh"), help='ssh and its options, as in "ssh -F file"'
    )
    return parser


def _arguments(pairs: list[str], switches: list[str]) -> dict[str, str | bool]:
    arguments: dict[str, str | bool] = dict.fromkeys(switches, True)
    for pair in pairs:
        name, equals, value = pair.partition("=")
        if not equals:
            raise ValueError(f"--arg takes NAME=VALUE, not: {pair}")
        arguments[name] = value
    return arguments


def _split(command: str) -> list[str]:
    """Words as a shell reads them, except that on Windows a backslash is a part of a path."""
    lexer: shlex.shlex = shlex.shlex(command, posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if os.name == "nt":
        lexer.escape = ""
    return list(lexer)


def _read(file: Path) -> str:
    return sys.stdin.read() if str(file) == "-" else file.read_text(encoding="utf-8-sig")


def exit_status(code: int) -> int:
    """A Windows exit code as one that fits a process here. A failure never turns into 0 because its low byte is 0."""
    return code & 0xFF or (1 if code else 0)


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser: argparse.ArgumentParser = _parser()
    options: argparse.Namespace = parser.parse_args()
    try:
        is_piped: bool = options.command is None and options.file is None
        if is_piped and options.stdin is not None and str(options.stdin) == "-":
            raise ValueError("standard input can be the script or its data, not both; give the script with -c or -f")
        if is_piped and sys.stdin.isatty():
            raise ValueError("there is no script: use -c, -f or standard input")
        script: str = options.command if options.command is not None else _read(options.file or Path("-"))
        result: Result = run_script(
            options.host,
            script,
            _arguments(options.arg, options.switch),
            data="" if options.stdin is None else _read(options.stdin),
            shell=cast(Shell, options.shell),
            timeout_seconds=options.timeout,
            ssh=_split(options.ssh),
        )
    except (ValueError, OSError) as error:
        print(f"win-ssh: {error}", file=sys.stderr)
        sys.exit(USAGE_CODE)
    except WinSshError as error:
        print(f"win-ssh: {error}", file=sys.stderr)
        sys.exit(TIMED_OUT_CODE if isinstance(error, TimedOut) else LOST_CODE)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    status: int = exit_status(result.code)
    if status != result.code:
        print(f"win-ssh: the script's exit code was {result.code}", file=sys.stderr)
    sys.exit(status)
