"""Run PowerShell or cmd on a Windows machine over ssh, with nothing to quote and the script's real exit code.

    from uppercut_win_ssh import run_script

    result = run_script("workstation", "param($Name) Get-Item $Name | Select-Object -Expand Length", {"Name": "C:\\\\a b.txt"})
    result.code, result.stdout, result.stderr

A command line typed at a Mac passes through its shell, through ssh, which joins the words, through the Windows account's
default shell and through the PowerShell that is started, and each of them reads quotes its own way. Here that command line
is always the same short encoded starter. The script, its arguments and any data go over standard input.

Standard library only.
"""

from __future__ import annotations

import base64
import html
import re
import secrets
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from typing import Final, Literal, TypeAlias

__all__ = ["CommandLost", "HostUnreachable", "Result", "Shell", "TimedOut", "WinSshError", "run_script"]

# pwsh is PowerShell 7, powershell is the Windows PowerShell 5.1 that every Windows has.
Shell: TypeAlias = Literal["pwsh", "powershell", "cmd"]

SSH: Final[tuple[str, ...]] = ("ssh",)
SSH_OPTIONS: Final[tuple[str, ...]] = (
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=15",
    "-o",
    "ServerAliveInterval=15",
    "-o",
    "ServerAliveCountMax=4",
)
ANSI: Final[re.Pattern[str]] = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ARGUMENT_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
CLIXML_HEAD: Final[str] = "#< CLIXML"
CLIXML_BLOCK: Final[re.Pattern[str]] = re.compile(r"<Objs Version=.*?(?:</Objs>\n?|\Z)", re.DOTALL)


class WinSshError(Exception):
    """The script's result is not known."""


class HostUnreachable(WinSshError):
    """ssh failed, or PowerShell did not start there. The script did not run."""


class CommandLost(WinSshError):
    """The connection ended after the script had started. It may have run, or part of it."""


class TimedOut(WinSshError):
    """No answer in time. Windows ends the script with its connection, but not a process it left detached."""


@dataclass(frozen=True)
class Result:
    """How the script ended. `code` is what it passed to `exit`, or how its last command ended."""

    code: int
    stdout: str
    stderr: str


def _encode(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _starter() -> str:
    """The fixed command, as PowerShell's -EncodedCommand takes it. cmd.exe cuts a command line at 8191 characters."""
    lines: list[str] = resources.files(__name__).joinpath("bootstrap.ps1").read_text(encoding="utf-8").splitlines()
    text: str = "\n".join(line.strip() for line in lines)
    return base64.b64encode(text.encode("utf-16-le")).decode("ascii")


def _pack_arguments(arguments: Mapping[str, str | bool]) -> list[str]:
    packed: list[str] = []
    for name, value in arguments.items():
        if ARGUMENT_NAME.fullmatch(name) is None:
            raise ValueError(f"not a PowerShell parameter name: {name!r}")
        packed.append(
            f"{_encode(name)}:b:{int(value)}" if isinstance(value, bool) else f"{_encode(name)}:s:{_encode(value)}"
        )
    return packed


def _decode_clixml(text: str) -> str:
    """PowerShell's serialized error stream as plain lines. Progress records are dropped."""
    lines: list[str] = []
    for stream, body in re.findall(r'<S S="(\w+)">(.*?)</S>', text, re.DOTALL):
        plain: str = re.sub(r"_x([0-9A-Fa-f]{4})_", lambda found: chr(int(found.group(1), 16)), html.unescape(body))
        lines.append(plain if stream == "Error" else f"{stream.upper()}: {plain}")
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def _plain_block(found: re.Match[str]) -> str:
    """A block as text. One that is cut off before its first text is shown as it is, and not dropped."""
    block: str = found.group()
    return _decode_clixml(block) or ("" if "</Objs>" in block else block)


def _readable(stderr: str) -> str:
    """Standard error without color codes, and with PowerShell's serialized blocks turned into text.

    A block's `#< CLIXML` comes when the first error does and its `<Objs>` when the script ends, so what other programs
    wrote stands between the two. A block that was cut off runs to the end.
    """
    text: str = stderr.replace("\r\n", "\n")
    if CLIXML_HEAD in text:
        text = CLIXML_BLOCK.sub(_plain_block, text)
        text = re.sub(rf"{re.escape(CLIXML_HEAD)}\n?", "", text)
    return ANSI.sub("", text)


@dataclass(frozen=True)
class _Marks:
    """What the starter reported on standard error, and what is left of it."""

    has_started: bool
    code: int | None
    rest: str


def _read_marks(stderr: str, tag: str) -> _Marks:
    """Take the starter's lines out. The tag is new for each run, so the script's own output cannot pass for them."""
    kept: list[str] = []
    has_started: bool = False
    code: int | None = None
    for line in stderr.splitlines(keepends=True):
        # Another program may have left its line without an end.
        before, found, after = line.partition(tag)
        if not found:
            kept.append(line)
            continue
        kept.append(before)
        word, _, number = after.strip().partition(" ")
        has_started = has_started or word == "start"
        if word == "end":
            code = int(number)
    return _Marks(has_started, code, "".join(kept))


def run_script(
    host: str,
    script: str,
    arguments: Mapping[str, str | bool] | None = None,
    *,
    data: str = "",
    shell: Shell = "pwsh",
    timeout_seconds: float = 600,
    ssh: Sequence[str] = SSH,
) -> Result:
    """Run a script on a Windows machine and wait for it.

    PowerShell gets `arguments` as named parameters (a bool is a switch) and `data` in `$WinSshStdin`. For `cmd`, `script`
    is the text of a .cmd file and `data` its standard input. `ssh` is the program and options to start it with.

    Raises HostUnreachable when the script did not start, and CommandLost or TimedOut when its end is not known.
    """
    if shell == "cmd" and arguments:
        raise ValueError("cmd takes no named arguments; write them into the script")
    tag: str = f"win-ssh-{secrets.token_hex(8)}"
    header: list[str] = [tag, "cmd" if shell == "cmd" else "ps1", _encode(script), *_pack_arguments(arguments or {})]
    program: str = "powershell" if shell == "powershell" else "pwsh"
    remote: str = f"{program} -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {_starter()}"
    try:
        done: subprocess.CompletedProcess[bytes] = subprocess.run(
            [*ssh, *SSH_OPTIONS, host, remote],
            input=f"{' '.join(header)}\n{data}".encode(),
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise TimedOut(f"no answer from {host} after {timeout_seconds:g} s") from error
    except OSError as error:
        raise HostUnreachable(f"could not start {ssh[0]}: {error}") from error
    marks: _Marks = _read_marks(done.stderr.decode("utf-8", "replace"), tag)
    stdout: str = done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    stderr: str = _readable(marks.rest)
    if marks.code is not None:
        return Result(marks.code, stdout, stderr)
    words: str = " | ".join(line.strip() for line in stderr.strip().splitlines()[-3:]) or f"ssh exit {done.returncode}"
    if not marks.has_started:
        raise HostUnreachable(f"the script did not start on {host}: {words}")
    raise CommandLost(f"the script started on {host} but did not report its end: {words}")
