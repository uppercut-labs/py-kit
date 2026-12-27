"""The command: separate programs that share one borrowed phone."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

import pytest

from .conftest import APP, MODEL, SmallAdb, StandIn, apk
from .stand_in.phone_tools import PhoneFile


class Command:
    """Runs `android-device` with its note in the test's folder."""

    def __init__(self, folder: Path, adb: Path) -> None:
        self.note: Path = folder / "state" / "session.json"
        self.start: list[str] = [
            sys.executable,
            "-m",
            "uppercut_android_device",
            f"--adb={adb}",
            f"--session={self.note}",
        ]

    def __call__(self, *arguments: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*self.start, *map(str, arguments)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=60,
        )


@pytest.fixture
def command(tmp_path: Path, small_adb: SmallAdb, stand_in: StandIn) -> Command:
    small_adb.write({"phones": [stand_in.known()], "reachable": {}, "announced": {}})
    return Command(tmp_path, small_adb.program)


BORROW: Final[tuple[str, ...]] = (
    "borrow",
    "--package",
    APP,
    "--model",
    MODEL,
    "--by",
    "nightly check",
)


def test_a_run_of_separate_commands(command: Command, stand_in: StandIn, tmp_path: Path) -> None:
    content: PhoneFile = stand_in.read()
    content["wakefulness"] = "Dozing"
    stand_in.write(content)
    picture: Path = tmp_path / "shot.png"
    steps: list[tuple[tuple[str | Path, ...], str]] = [
        (("devices",), "STANDIN01  device  SM_X100\n"),
        (BORROW, f"borrowed STANDIN01 for {APP}\n"),
        (("install", apk(tmp_path)), "installed app-release.apk\n"),
        (("tap", "New note"), "pressed New note at (240, 260)\n"),
        (("wait-for", "--part", "here"), "  540  1200  Write here\n"),
        (("screenshot", picture, "--crop", "10"), f"{picture}\n"),
        (("give-back",), "the app is stopped, the screen is off\n"),
    ]
    for index, (arguments, output) in enumerate(steps):
        done: subprocess.CompletedProcess[str] = command(*arguments)
        assert (done.returncode, done.stdout, done.stderr) == (0, output, "")
        if index == 2:
            launched: subprocess.CompletedProcess[str] = command("launch")
            assert launched.stdout.startswith("started in 412 ms; for its log: --since '")
            state: subprocess.CompletedProcess[str] = command("state")
            assert json.loads(state.stdout)["front"] == APP
            texts: list[str] = command("screen").stdout.splitlines()
            assert "  540   850  Sync  (off)" in texts
            assert not any("Someone else" in text for text in texts)
    assert not command.note.exists()
    assert picture.exists()


def test_nothing_is_touched_without_borrowing(command: Command, stand_in: StandIn) -> None:
    for arguments in (("tap", "New note"), ("launch",), ("give-back",), ("logs",)):
        done: subprocess.CompletedProcess[str] = command(*arguments)
        assert done.returncode == 1
        assert "no phone is borrowed" in done.stderr
    assert stand_in.calls == []


def test_two_runs_at_once(command: Command) -> None:
    assert command(*BORROW).returncode == 0
    second: subprocess.CompletedProcess[str] = command(*BORROW)
    assert second.returncode == 3
    assert "borrowed by nightly check since 20" in second.stderr
    assert command("give-back").returncode == 0
    assert command(*BORROW).returncode == 0


def test_a_phone_that_could_not_be_borrowed_is_not_taken(
    command: Command, stand_in: StandIn
) -> None:
    assert command("borrow", "--package", APP, "--model", "Pixel 9").returncode == 3
    assert not command.note.exists()
    content: PhoneFile = stand_in.read()
    content["front"] = "com.other"
    stand_in.write(content)
    busy: subprocess.CompletedProcess[str] = command(*BORROW)
    assert busy.returncode == 3
    assert "com.other is open" in busy.stderr
    assert not command.note.exists()


def test_ctrl_c_ends_the_wait(command: Command, stand_in: StandIn) -> None:
    content: PhoneFile = stand_in.read()
    content["front"] = "com.other"
    stand_in.write(content)
    waiting: subprocess.Popen[str] = subprocess.Popen(
        [*command.start, *BORROW, "--wait", "60"], stderr=subprocess.PIPE, text=True
    )
    assert waiting.stderr is not None
    assert "waiting: STANDIN01 is in use" in waiting.stderr.readline()
    assert command.note.exists()
    waiting.send_signal(signal.SIGINT)
    waiting.communicate(timeout=20)
    assert waiting.returncode != 0
    assert not command.note.exists()


def test_a_phone_that_is_gone(command: Command, small_adb: SmallAdb) -> None:
    assert command(*BORROW).returncode == 0
    small_adb.write({"phones": [], "reachable": {}, "announced": {}})
    lost: subprocess.CompletedProcess[str] = command("give-back")
    assert lost.returncode == 3
    assert "not found" in lost.stderr
    # The note stays, since the phone was not given back.
    assert command.note.exists()
    assert command("give-back", "--forget").returncode == 0
    assert not command.note.exists()


def test_another_phone_at_the_borrowed_address(command: Command, stand_in: StandIn) -> None:
    assert command(*BORROW).returncode == 0
    stand_in.write({**stand_in.read(), "number": "OTHER"})
    for arguments in (("launch",), ("stop",), ("give-back",)):
        done: subprocess.CompletedProcess[str] = command(*arguments)
        assert done.returncode == 3
        assert "is now OTHER, and STANDIN01 was borrowed" in done.stderr
    assert stand_in.calls == []
    assert command.note.exists()


def test_a_killed_borrow_can_be_cleared(command: Command, stand_in: StandIn) -> None:
    content: PhoneFile = stand_in.read()
    content["front"] = "com.other"
    stand_in.write(content)
    waiting: subprocess.Popen[str] = subprocess.Popen(
        [*command.start, *BORROW, "--wait", "60"], stderr=subprocess.PIPE, text=True
    )
    assert waiting.stderr is not None
    waiting.stderr.readline()
    waiting.kill()
    waiting.communicate(timeout=20)
    for arguments in (("give-back",), BORROW):
        assert "`android-device give-back --forget`" in command(*arguments).stderr
    assert command("give-back", "--forget").returncode == 0
    assert not command.note.exists()
    assert command("give-back", "--forget").returncode == 1


def test_a_picture_that_cannot_be_saved(command: Command, tmp_path: Path) -> None:
    assert command(*BORROW).returncode == 0
    assert command("launch").returncode == 0
    done: subprocess.CompletedProcess[str] = command("screenshot", tmp_path / "none" / "shot.png")
    assert done.returncode == 1
    assert "No such file" in done.stderr
    assert "Traceback" not in done.stderr


def test_crashes_set_the_exit_status(command: Command, stand_in: StandIn) -> None:
    assert command(*BORROW).returncode == 0
    assert command("crashes").returncode == 0
    content: PhoneFile = stand_in.read()
    line: str = "12-26 10:00:06.000 10321  900  900 E AndroidRuntime: FATAL EXCEPTION: main"
    content["log"] = [line]
    stand_in.write(content)
    done: subprocess.CompletedProcess[str] = command("crashes", "--since", "12-26 10:00:00.000")
    assert done.returncode == 1
    assert done.stdout == "12-26 10:00:06.000 900 E AndroidRuntime: FATAL EXCEPTION: main\n"
    assert command("logs").stdout == done.stdout


@pytest.mark.parametrize("arguments", [(), ("tap",), ("press", "back;x"), ("fly",)])
def test_wrong_use(command: Command, stand_in: StandIn, arguments: tuple[str, ...]) -> None:
    assert command(*BORROW).returncode == 0
    assert command(*arguments).returncode == 2
    assert stand_in.calls == []


@pytest.mark.parametrize("content", ["", "[]", '{"by": "x", "since": "y"}', '{"serial": 1}'])
def test_a_damaged_note(command: Command, stand_in: StandIn, content: str) -> None:
    command.note.parent.mkdir()
    command.note.write_text(content, encoding="utf-8")
    assert command("tap", "New note").returncode == 1
    assert command(*BORROW).returncode == 3
    assert command("give-back", "--forget").returncode == 0
    assert command(*BORROW).returncode == 0
    assert stand_in.calls == []


def test_the_wait_is_measured(command: Command, stand_in: StandIn) -> None:
    content: PhoneFile = stand_in.read()
    content["front"] = "com.other"
    stand_in.write(content)
    started: float = time.monotonic()
    assert command(*BORROW, "--wait", "1").returncode == 3
    assert 1 <= time.monotonic() - started < 10


def test_a_text_that_the_terminal_cannot_show(command: Command, monkeypatch: pytest.MonkeyPatch) -> None:
    assert command(*BORROW).returncode == 0
    assert command("launch").returncode == 0
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")
    done: subprocess.CompletedProcess[str] = command("screen")
    assert (done.returncode, done.stderr) == (0, "")
    assert "Tom's \\xe9t\\xe9 & <b>" in done.stdout
