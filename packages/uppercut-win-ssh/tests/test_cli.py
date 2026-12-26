"""The win-ssh command as a process, for its exit codes and streams."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from uppercut_win_ssh.cli import exit_status

from .conftest import SshHost


def win_ssh(windows: SshHost, *arguments: str, given: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from uppercut_win_ssh.cli import main; main()", "--ssh", " ".join(f'"{word}"' for word in windows.ssh), *arguments],
        input=given,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_the_script_comes_from_an_option_a_file_or_standard_input(windows: SshHost, tmp_path: Path) -> None:
    given: subprocess.CompletedProcess[str] = win_ssh(windows, "windows", "-c", "'said'; exit 3")
    assert (given.returncode, given.stdout, given.stderr) == (3, "said\n", "")
    assert win_ssh(windows, "windows", given="'piped'\n").stdout == "piped\n"
    file: Path = tmp_path / "a script.ps1"
    file.write_text('\ufeffparam($Name, [switch]$Loud) "$Name $Loud $WinSshStdin"', encoding="utf-8")
    options: list[str] = ["-f", str(file), "--arg", "Name=a=b c", "--switch", "Loud", "--stdin", "-"]
    assert win_ssh(windows, "windows", *options, given="data").stdout == "a=b c True data\n"


@pytest.mark.parametrize(
    ("arguments", "code", "words"),
    [
        (["windows", "-c", "1", "--arg", "nope"], 2, "--arg takes NAME=VALUE"),
        (["windows", "-f", "/no/such/file"], 2, "No such file"),
        (["windows", "--stdin", "-"], 2, "not both"),
        (["windows", "-c", "[Environment]::Exit(0)"], 255, "did not report its end"),
        (["windows", "-c", "Start-Sleep 20", "--timeout", "3"], 124, "no answer"),
    ],
)
def test_its_own_exit_codes(windows: SshHost, arguments: list[str], code: int, words: str) -> None:
    done: subprocess.CompletedProcess[str] = win_ssh(windows, *arguments)
    assert (done.returncode, done.stdout) == (code, "")
    assert words in done.stderr


def test_a_large_exit_code_is_never_turned_into_success(windows: SshHost) -> None:
    assert [exit_status(code) for code in (0, 1, 255, 256, -1, -1073741824)] == [0, 1, 255, 1, 255, 1]
    done: subprocess.CompletedProcess[str] = win_ssh(windows, "windows", "-c", "exit 512")
    assert done.returncode == 1
    assert "exit code was 512" in done.stderr
