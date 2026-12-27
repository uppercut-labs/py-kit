"""A stand-in phone, reached with a small stand-in `adb` and, where it is installed, the real one."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from uppercut_android_device import Phone, connect

from .stand_in.adb_program import Known, World
from .stand_in.adbd import PhoneDaemon
from .stand_in.phone_tools import PhoneFile

# The stand-in phone runs its commands in a real sh, with programs that Windows cannot start.
collect_ignore: list[str] = ["test_choosing.py", "test_cli.py", "test_phone.py"] if sys.platform == "win32" else []

HERE: Final[Path] = Path(__file__).parent / "stand_in"
APP: Final[str] = "com.example.notes"
MODEL: Final[str] = "SM-X100"
HOME_APP: Final[str] = "com.example.launcher"
COMMANDS: Final[tuple[str, ...]] = (
    "dumpsys",
    "getprop",
    "input",
    "am",
    "cmd",
    "pm",
    "pidof",
    "uiautomator",
    "screencap",
    "logcat",
)


def script(path: Path, *command: str | Path) -> Path:
    quoted: str = " ".join(f"'{part}'" for part in command)
    path.write_text(f'#!/bin/sh\nexec {quoted} "$@"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


class StandIn:
    """One stand-in phone in a folder: its file, and the commands that read and change it."""

    def __init__(self, folder: Path, model: str = MODEL) -> None:
        self.folder: Path = folder
        self.serial: str = "STANDIN01"
        self.file: Path = folder / "phone.json"
        commands: Path = folder / "bin"
        commands.mkdir(parents=True)
        for name in COMMANDS:
            script(commands / name, sys.executable, "-I", "-S", HERE / "phone_tools.py", name)
        self.write(fresh_phone(model))

    def read(self) -> PhoneFile:
        content: PhoneFile = json.loads(self.file.read_text(encoding="utf-8"))
        return content

    def write(self, content: PhoneFile) -> None:
        self.file.write_text(json.dumps(content), encoding="utf-8")

    @property
    def calls(self) -> list[str]:
        return self.read()["calls"]

    def run_shell(self, line: str) -> subprocess.Popen[bytes]:
        environment: dict[str, str] = {
            "PATH": f"{self.folder / 'bin'}:/usr/bin:/bin",
            "STAND_IN_PHONE": str(self.file),
        }
        pipe: int = subprocess.PIPE
        return subprocess.Popen(
            ["sh", "-c", line], env=environment, stdin=pipe, stdout=pipe, stderr=pipe
        )

    def known(self) -> Known:
        return {
            "serial": self.serial,
            "state": "device",
            "model": self.read()["model"],
            "folder": str(self.folder),
        }


def fresh_phone(model: str) -> PhoneFile:
    """Awake on its home screen, with the app installed and not running."""
    return {
        "model": model,
        "number": "STANDIN01",
        "wakefulness": "Awake",
        "locked": False,
        "locks_when_dark": False,
        "behind": HOME_APP,
        "front": HOME_APP,
        "pop_up": False,
        "bubble": "",
        "shade_reads": 0,
        "home": HOME_APP,
        "packages": {
            APP: {
                "uid": 10321,
                "signer": "release",
                "version": 5,
                "activity": ".Main",
                "running": False,
                "installs": 1,
            },
            f"{APP}.debug": {
                "uid": 10322,
                "signer": "debug",
                "version": 5,
                "activity": ".Main",
                "running": False,
                "installs": 1,
            },
        },
        "screens": {
            "main": [
                {"box": [0, 0, 1080, 2400], "text": ""},
                {
                    "box": [40, 200, 1040, 320],
                    "text": "",
                    "description": "New note",
                    "goes_to": "note",
                },
                {"box": [80, 220, 400, 300], "text": "New note"},
                {
                    "box": [40, 400, 1040, 520],
                    "text": "Tom's \u00e9t\u00e9 & <b>",
                    "id": f"{APP}:id/title",
                },
                {"box": [40, 600, 500, 700], "text": "Delete"},
                {"box": [540, 600, 1040, 700], "text": "Delete", "goes_to": "gone"},
                {"box": [40, 800, 1040, 900], "text": "Sync", "disabled": True},
                {"box": [40, 1000, 1040, 1000], "text": "Folded"},
                {"box": [40, 1100, 1040, 1200], "text": "Someone else's", "package": "com.other"},
            ],
            "note": [{"box": [0, 0, 1080, 2400], "text": "Write here"}],
            "gone": [{"box": [0, 0, 1080, 2400], "text": "Deleted"}],
        },
        "screen": "main",
        "busy_dumps": 0,
        "start_fails": "",
        "log": ["12-26 09:00:00.000  1000 1200 1200 I ActivityManager: Displayed"],
        "calls": [],
    }


class SmallAdb:
    """The stand-in `adb` program and the world it knows."""

    def __init__(self, folder: Path) -> None:
        self.world_file: Path = folder / "world.json"
        self.program: Path = script(folder / "adb", sys.executable, HERE / "adb_program.py")
        self.write({"phones": [], "reachable": {}, "announced": {}})

    def write(self, world: World) -> None:
        self.world_file.write_text(json.dumps(world), encoding="utf-8")


@pytest.fixture
def small_adb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SmallAdb:
    adb: SmallAdb = SmallAdb(tmp_path)
    monkeypatch.setenv("ADB_WORLD", str(adb.world_file))
    return adb


@pytest.fixture
def real_adb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The installed adb with a server of its own, so the user's server and phones are not touched."""
    program: str | None = shutil.which("adb")
    if program is None:
        pytest.skip("adb is not installed")
    with socket.create_server(("127.0.0.1", 0)) as free:
        port: int = free.getsockname()[1]
    monkeypatch.setenv("ANDROID_ADB_SERVER_PORT", str(port))
    monkeypatch.setenv("ADB_MDNS_AUTO_CONNECT", "0")
    monkeypatch.setenv("ADB_MDNS_OPENSCREEN", "0")
    monkeypatch.setenv("ADB_USB", "0")
    monkeypatch.setenv("ANDROID_USER_HOME", str(tmp_path / "android"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    yield Path(program)
    subprocess.run([program, "kill-server"], capture_output=True, check=False, timeout=20)


@pytest.fixture
def stand_in(tmp_path: Path) -> StandIn:
    return StandIn(tmp_path / "phone")


@pytest.fixture(params=["small adb", "real adb"])
def phone(request: pytest.FixtureRequest, stand_in: StandIn) -> Iterator[Phone]:
    """The package's own Phone, connected to the stand-in."""
    if request.param == "small adb":
        small: SmallAdb = request.getfixturevalue("small_adb")
        small.write({"phones": [stand_in.known()], "reachable": {}, "announced": {}})
        yield connect(APP, serial=stand_in.serial, model=MODEL, adb=small.program)
        return
    program: Path = request.getfixturevalue("real_adb")
    daemon: PhoneDaemon = PhoneDaemon(MODEL, stand_in.run_shell)
    try:
        yield connect(APP, serial=f"127.0.0.1:{daemon.port}", model=MODEL, adb=program)
    finally:
        daemon.close()


def apk(folder: Path, *, package: str = APP, signer: str = "release", version: int = 6) -> Path:
    """What the stand-in phone reads as an APK."""
    path: Path = folder / "app-release.apk"
    content: dict[str, str | int] = {"package": package, "signer": signer, "version": version}
    # Large enough to need more than one message on the way.
    path.write_text(json.dumps(content) + " " * 700_000, encoding="utf-8")
    return path
