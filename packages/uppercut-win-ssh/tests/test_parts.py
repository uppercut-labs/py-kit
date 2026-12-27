"""What does not need a connection: the size of the starter, and PowerShell's serialized errors."""

from __future__ import annotations

import base64
from typing import Final

import uppercut_win_ssh

# As Windows PowerShell writes it when its error stream is not a console.
CLIXML: Final[str] = (
    '#< CLIXML\r\n<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
    '<Obj S="progress" RefId="0"><TN RefId="0"><T>System.Management.Automation.PSCustomObject</T></TN>'
    '<MS><I64 N="SourceId">1</I64><PR N="Record"><AV>Preparing modules for first use.</AV></PR></MS></Obj>'
    '<S S="Error">Get-Item : Cannot find path &apos;C:\\x &amp; y&apos;_x000D__x000A_</S>'
    '<S S="Error">At line:1 char:1_x000D__x000A_</S><S S="warning">_x001B_[33mcareful</S></Objs>'
)


def test_the_starter_fits_a_windows_command_line() -> None:
    encoded: str = uppercut_win_ssh._starter()
    assert len(f"powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {encoded}") < 8191
    assert base64.b64decode(encoded).decode("utf-16-le").startswith("$ProgressPreference")


def test_serialized_errors_become_text() -> None:
    readable: str = uppercut_win_ssh._readable(f"before\r\n{CLIXML}\r\nafter")
    assert readable == "before\nGet-Item : Cannot find path 'C:\\x & y'\r\nAt line:1 char:1\r\nWARNING: careful\nafter"


def test_what_a_program_wrote_while_powershell_held_its_errors_back_stays() -> None:
    head, body = CLIXML.split("\r\n", 1)
    readable: str = uppercut_win_ssh._readable(f"{head}\r\nfrom a program\r\n{body}")
    assert readable.startswith("from a program\nGet-Item : Cannot find path")
    assert uppercut_win_ssh._readable(f"{head}\r\n<Objs Version=\"1.1.0.1\"><Obj S=\"progress\"></Obj></Objs>") == ""


def test_a_serialized_error_that_was_cut_off_is_still_shown() -> None:
    assert "Cannot find path" in uppercut_win_ssh._readable(CLIXML[:400])
