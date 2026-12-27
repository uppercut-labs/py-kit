"""Scripts in a real PowerShell 7, through a real ssh where the tests can start one."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

from uppercut_win_ssh import CommandLost, HostUnreachable, Result, TimedOut, run_script

from .conftest import SshHost

IS_WINDOWS: Final[bool] = sys.platform == "win32"
# A program that is not PowerShell and ends with 5.
FIVE: Final[str] = "cmd.exe /d /c 'exit 5'" if IS_WINDOWS else "/bin/sh -c 'exit 5'"
ODD: Final[str] = """it's "quoted" $HOME `tick` $(1+1) %PATH% ^& | < > ; 'x' \\ \\\\ "" * ? é 日本 😀 {0} @{a=1} --% #"""


@pytest.fixture
def run(windows: SshHost) -> Callable[..., Result]:
    def call(script: str, arguments: dict[str, str | bool] | None = None, data: str = "") -> Result:
        return run_script(windows.name, script, arguments, data=data, ssh=windows.ssh)

    return call


def test_every_awkward_character_arrives(run: Callable[..., Result]) -> None:
    here_string: Result = run(f"@'\n{ODD}\n'@")
    assert (here_string.code, here_string.stdout, here_string.stderr) == (0, ODD + "\n", "")
    argument: Result = run(
        "param([string]$Text, [string]$Empty = 'unset') $Text; \"[$Empty]\"", {"Text": ODD, "Empty": ""}
    )
    assert argument.stdout == f"{ODD}\n[]\n"
    lines: str = f"{ODD}\nsecond line\n"
    assert run("[Console]::Out.Write($WinSshStdin)", data=lines).stdout == lines


def test_arguments_keep_their_type(run: Callable[..., Result]) -> None:
    script: str = 'param([switch]$Force, [switch]$Quiet, [int]$Count, $When) "$Force $Quiet $($Count + 1) $($When.GetType().Name) $When"'
    result: Result = run(script, {"Force": True, "Quiet": False, "Count": "41", "When": "2026-12-26T00:00:00Z"})
    assert result.stdout == "True False 42 String 2026-12-26T00:00:00Z\n"
    with pytest.raises(ValueError, match="parameter name"):
        run("1", {"a b": "x"})


@pytest.mark.parametrize(
    ("script", "code"),
    [
        ("'fine'", 0),
        ("exit 0", 0),
        ("exit 7", 7),
        ("exit 3221225786 - 4294967296", -1073741510),
        (FIVE, 5),
        (f"if ($true) {{ {FIVE} }}", 5),
        (f"{FIVE}  # a comment at the end", 5),
        # The command that failed was followed by one that did not.
        (f"{FIVE}\n'and on'", 0),
        (f"{FIVE}\nexit 0", 0),
        (f"{FIVE}; exit $LASTEXITCODE", 5),
        ("Get-Process no-such-process -ErrorAction SilentlyContinue", 0),
        ("Get-Item /no/such/file", 1),
        ("throw 'stop'", 1),
        ("this is not (PowerShell", 1),
        ("begin { 'a' } end { 'b' }", 0),
        ("", 0),
    ],
)
def test_exit_code(run: Callable[..., Result], script: str, code: int) -> None:
    assert run(script).code == code


def test_output_is_whole_and_apart(run: Callable[..., Result]) -> None:
    result: Result = run(
        "'x' * 5000; Write-Warning 'careful'; [Console]::Error.Write('no end'); 1..3 | Write-Output; 'é'"
    )
    assert "x" * 5000 + "\n" in result.stdout
    assert result.stdout.endswith("1\n2\n3\né\n")
    # Warnings arrive on their own time, so they can stand before the other text or after it.
    assert sorted(result.stderr.replace("no end", "").split("\n")) == ["", "WARNING: careful"]
    assert "no end" in result.stderr


def test_an_error_that_does_not_end_the_script_is_still_shown(run: Callable[..., Result]) -> None:
    result: Result = run("$ErrorActionPreference = 'Continue'\nGet-Item /no/such/file\n'went on'")
    assert (result.code, result.stdout) == (0, "went on\n")
    assert "Cannot find path" in result.stderr


def test_an_error_is_readable(run: Callable[..., Result]) -> None:
    result: Result = run("'before'\nGet-Item '/no/such file'\n'after'")
    assert (result.code, result.stdout) == (1, "before\n")
    assert result.stderr.startswith("ERROR: ")
    assert "such file" in result.stderr
    assert "\x1b" not in result.stderr


def test_nothing_the_script_prints_passes_for_its_end(run: Callable[..., Result]) -> None:
    result: Result = run("[Console]::Error.WriteLine('win-ssh-0123456789abcdef end 0'); exit 4")
    assert (result.code, result.stderr) == (4, "win-ssh-0123456789abcdef end 0\n")


@pytest.mark.parametrize(("ending", "code"), [("'done'", 0), ("exit 3", 3), ("throw 'stop'", 1)])
def test_no_script_is_left_behind(run: Callable[..., Result], ending: str, code: int) -> None:
    # Only this run's own file counts: a script that lost its connection leaves one, and it may go at any time.
    # The folder is asked for, because sshd on macOS sets TMPDIR to the user's own whatever its settings say.
    result: Result = run(f"[IO.Path]::GetTempPath(); $PSCommandPath; Test-Path -LiteralPath $PSCommandPath\n{ending}")
    temporary, name, was_there, *_ = result.stdout.split("\n")
    script: Path = Path(name)
    assert (result.code, was_there) == (code, "True")
    assert script.name.startswith("win-ssh-")
    assert script.parent.samefile(temporary)
    assert not script.exists()


def test_a_script_that_ends_its_own_process_is_not_called_a_success(run: Callable[..., Result]) -> None:
    with pytest.raises(CommandLost, match="did not report its end"):
        run("[Environment]::Exit(0)")


def test_no_answer_in_time(windows: SshHost) -> None:
    with pytest.raises(TimedOut, match="after 3 s"):
        run_script(windows.name, "Start-Sleep 20", ssh=windows.ssh, timeout_seconds=3)


def test_a_connection_that_is_lost_or_never_made(windows: SshHost) -> None:
    with pytest.raises(CommandLost):
        run_script(windows.name, "Stop-Process -Id $PID -Force", ssh=windows.ssh)
    with pytest.raises(HostUnreachable, match="Connection refused"):
        run_script("nobody@127.0.0.1", "1", ssh=("ssh", "-F", "none", "-p", "1"))
    with pytest.raises(HostUnreachable, match="could not start"):
        run_script(windows.name, "1", ssh=("/no/such/ssh",))


@pytest.mark.skipif(IS_WINDOWS, reason="cmd.exe is a stand-in here, which shows what it was given")
def test_cmd_gets_a_file_with_windows_line_ends_and_its_input(windows: SshHost) -> None:
    script: str = "echo %PATH% é\nsh cat; exit 6"
    result: Result = run_script(windows.name, script, data="from here", shell="cmd", ssh=windows.ssh)
    first, dump, rest = result.stdout.split("\n", 2)
    assert first == "cmd /d /c"
    assert dump.startswith(r"@echooff\r\nchcp65001>nul\r\necho%PATH%")
    assert dump.endswith(r"\r\nshcat;exit6\r\n")
    assert rest == "from here\n"
    assert result.code == 6
    with pytest.raises(ValueError, match="no named arguments"):
        run_script(windows.name, "x", {"a": "b"}, shell="cmd", ssh=windows.ssh)


@pytest.mark.skipif(shutil.which("powershell") is not None, reason="it is there")
def test_a_shell_that_is_not_there_is_said_so(windows: SshHost) -> None:
    with pytest.raises(HostUnreachable, match="powershell"):
        run_script(windows.name, "1", shell="powershell", ssh=windows.ssh)


@pytest.mark.skipif(not IS_WINDOWS, reason="needs the real cmd.exe")
def test_the_real_cmd(windows: SshHost) -> None:
    script: str = 'echo [%OS%] é "a & b"\nfor %%i in (1 2) do echo %%i\nmore\nexit /b 6'
    result: Result = run_script(windows.name, script, data="from here", shell="cmd", ssh=windows.ssh)
    assert result.stdout.rstrip().split("\n") == ['[Windows_NT] é "a & b"', "1", "2", "from here"]
    assert result.code == 6


@pytest.mark.skipif(not IS_WINDOWS, reason="needs Windows PowerShell 5.1")
def test_windows_powershell(windows: SshHost) -> None:
    def call(script: str, arguments: dict[str, str | bool] | None = None, data: str = "") -> Result:
        return run_script(windows.name, script, arguments, data=data, shell="powershell", ssh=windows.ssh)

    given: Result = call("param($Text, [switch]$Loud) $Text; \"$Loud\"; $PSVersionTable.PSVersion.Major", {"Text": ODD, "Loud": True})
    assert (given.code, given.stdout, given.stderr) == (0, f"{ODD}\nTrue\n5\n", "")
    lines: str = f"{ODD}\nsecond line\n"
    assert call("[Console]::Out.Write($WinSshStdin)", data=lines).stdout == lines
    assert [call(script).code for script in ("exit 7", FIVE, f"{FIVE}\n'and on'", "throw 'stop'")] == [7, 5, 0, 1]
    failed: Result = call("Get-Item 'C:/no/such file'")
    assert failed.code == 1 and failed.stderr.startswith("ERROR: ") and "such file" in failed.stderr
