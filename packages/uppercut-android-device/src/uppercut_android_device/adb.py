"""Runs `adb`, and picks the one phone that was meant."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from uppercut_android_device.errors import PhoneError, PhoneLost, PhoneNotFound

DEFAULT_TIMEOUT_SECONDS: Final[float] = 60.0
CONNECT_ATTEMPTS: Final[int] = 3
READY: Final[str] = "device"

# adb's own words when the phone it was talking to went away.
LOST: Final[re.Pattern[str]] = re.compile(
    r"device '[^']*' not found|device offline|no devices/emulators found|device unauthorized"
    r"|error: closed|device still (?:connecting|authorizing)|cannot connect to"
    r"|connection reset|protocol fault|device not found",
    re.IGNORECASE,
)
NETWORK_ADDRESS: Final[re.Pattern[str]] = re.compile(r"\S+:\d+")
# `adb mdns services` prints a name, a service type and an address in columns.
MDNS_LINE: Final[re.Pattern[str]] = re.compile(
    r"^(\S+)\s+_adb-tls-connect\._tcp\.?\s+(\S+:\d+)\s*$"
)


@dataclass(frozen=True)
class Listed:
    """One line of `adb devices -l`. `state` is `device` when it is ready."""

    serial: str
    state: str
    model: str


@dataclass(frozen=True)
class Answer:
    """What a finished adb command left behind."""

    exit_status: int
    output: bytes
    errors: str

    @property
    def text(self) -> str:
        return self.output.decode("utf-8", errors="replace").replace("\r\n", "\n")


@dataclass(frozen=True)
class Adb:
    """The adb program."""

    program: Path

    def run(self, *arguments: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Answer:
        """Runs one adb command and returns however it ended."""
        try:
            done: subprocess.CompletedProcess[bytes] = subprocess.run(
                [str(self.program), *arguments],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as error:
            raise PhoneError(f"there is no adb at {self.program}") from error
        except subprocess.TimeoutExpired as error:
            raise PhoneLost(
                f"adb {arguments[0]} did not end within {timeout:.0f} seconds"
            ) from error
        errors: str = done.stderr.decode("utf-8", errors="replace").strip()
        return Answer(done.returncode, done.stdout, errors)

    def devices(self) -> tuple[Listed, ...]:
        """Every phone and emulator adb knows, ready or not."""
        answer: Answer = self.run("devices", "-l")
        if answer.exit_status != 0:
            raise PhoneError(f"adb devices failed: {answer.errors or answer.text.strip()}")
        return parse_devices(answer.text)


def find_adb() -> Path:
    """The adb on the PATH, or the one in the Android SDK."""
    on_path: str | None = shutil.which("adb")
    if on_path is not None:
        return Path(on_path)
    name: str = "adb.exe" if sys.platform == "win32" else "adb"
    folders: list[Path] = [
        Path(value)
        for value in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"))
        if value
    ]
    local: str = os.environ.get("LOCALAPPDATA", "")
    if local:
        folders.append(Path(local) / "Android" / "Sdk")
    folders += [Path.home() / "Library/Android/sdk", Path.home() / "Android/Sdk"]
    for folder in folders:
        program: Path = folder / "platform-tools" / name
        if program.is_file():
            return program
    raise PhoneError("adb was not found on the PATH or in ANDROID_HOME")


def parse_devices(text: str) -> tuple[Listed, ...]:
    """Reads the output of `adb devices -l`."""
    found: list[Listed] = []
    for line in text.splitlines():
        # The state may be two words, as in "no permissions", and the serial never holds a space.
        match: re.Match[str] | None = re.match(r"^(\S+)\s+(\S.*)$", line)
        if match is None or line.startswith(("List of devices", "*")):
            continue
        rest: str = match[2]
        model: re.Match[str] | None = re.search(r"\bmodel:(\S+)", rest)
        found.append(Listed(match[1], rest.split()[0], model[1] if model else ""))
    return tuple(found)


def choose_device(adb: Adb, wanted: str | None) -> str:
    """The serial adb uses for the phone that is meant. Never simply the first of several.

    `wanted` is a serial as `adb devices` prints it, an address (`host:port`), which is connected
    when it is not yet, or the serial number on the phone's box. That number also finds the phone
    over Wi-Fi, where its port changes every time wireless debugging is switched on.
    """
    devices: tuple[Listed, ...] = adb.devices()
    if wanted is None:
        # One that is not ready counts too, as it does for adb: it may be the one that was meant.
        if len(devices) == 1 and devices[0].state == READY:
            return devices[0].serial
        ready: int = sum(device.state == READY for device in devices)
        raise PhoneNotFound(
            f"{len(devices)} phones are connected and {ready} ready, so say which one:"
            f" {_shown(devices)}"
        )
    listed: Listed | None = _listed_as(devices, wanted)
    if listed is not None and listed.state == READY:
        return listed.serial
    if NETWORK_ADDRESS.fullmatch(wanted):
        return _connect(adb, wanted)
    if listed is not None:
        raise PhoneNotFound(f"{wanted} is {listed.state}{_state_help(listed.state)}")
    address: str | None = _announced_address(adb, wanted)
    if address is not None:
        return _connect(adb, address)
    raise PhoneNotFound(f"{wanted} is not connected. adb lists {_shown(devices)}")


def _listed_as(devices: tuple[Listed, ...], wanted: str) -> Listed | None:
    """The phone listed under this serial, or under the name it has on the network."""
    for device in devices:
        if device.serial == wanted or device.serial.startswith(f"adb-{wanted}-"):
            return device
    return None


def _announced_address(adb: Adb, wanted: str) -> str | None:
    """Where the phone with this serial number says it is, when wireless debugging is on."""
    answer: Answer = adb.run("mdns", "services")
    for line in answer.text.splitlines():
        match: re.Match[str] | None = MDNS_LINE.match(line)
        if match is not None and match[1].startswith(f"adb-{wanted}-"):
            return match[2]
    return None


def _connect(adb: Adb, address: str) -> str:
    said: str = ""
    for attempt in range(CONNECT_ATTEMPTS):
        # adb connect exits with 0 even when it could not connect, so its list decides.
        answer: Answer = adb.run("connect", address, timeout=30)
        said = f"{answer.text} {answer.errors}".strip()
        listed: Listed | None = _listed_as(adb.devices(), address)
        if listed is not None and listed.state == READY:
            return address
        time.sleep(0.5 * (attempt + 1))
    raise PhoneNotFound(
        f"no phone answers at {address}: {said}. The port changes each time wireless debugging"
        " is switched on; `adb mdns services` shows the current one on the same network"
    )


def _state_help(state: str) -> str:
    if state == "unauthorized":
        return ": allow this computer in the question on the phone's screen"
    return ""


def _shown(devices: tuple[Listed, ...]) -> str:
    listed: list[str] = [
        " ".join(part for part in (device.serial, device.state, device.model) if part)
        for device in devices
    ]
    return ", ".join(listed) or "none"
