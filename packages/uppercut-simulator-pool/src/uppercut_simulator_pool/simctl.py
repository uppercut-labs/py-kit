"""Calls simctl and reads its lists."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

SIMCTL: Final[tuple[str, ...]] = ("xcrun", "simctl")
UDID: Final[re.Pattern[str]] = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
CALL_SECONDS: Final[int] = 120
BOOT_SECONDS: Final[int] = 900
SHUT_DOWN: Final[str] = "Shutdown"


class SimulatorError(RuntimeError):
    """The Mac cannot give this simulator: simctl failed, or what it lists does not fit the request."""


@dataclass(frozen=True)
class Device:
    """A simulator that simctl lists."""

    udid: str
    name: str
    state: str
    device_type: str
    runtime: str
    available: bool

    @property
    def is_shut_down(self) -> bool:
        """Whether it is off."""
        return self.state == SHUT_DOWN


@dataclass(frozen=True)
class DeviceType:
    """A model, such as iPhone 17 Pro."""

    identifier: str
    name: str
    family: str


@dataclass(frozen=True)
class Runtime:
    """An installed system, with the models it can run."""

    identifier: str
    name: str
    version: tuple[int, ...]
    device_types: tuple[DeviceType, ...]

    def runs(self, device_type: str) -> bool:
        """Whether a simulator of this model can have this system."""
        return any(kind.identifier == device_type for kind in self.device_types)


def simctl(*arguments: str, seconds: int = CALL_SECONDS) -> str:
    """What simctl printed. Raises SimulatorError with its own message when it fails or hangs."""
    command: str = " ".join(["simctl", *arguments[:2]])
    try:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [*SIMCTL, *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=seconds,
            stdin=subprocess.DEVNULL,
            start_new_session=True,  # A second Ctrl-C must not cut off the call that puts a simulator back.
        )
    except FileNotFoundError as error:
        raise SimulatorError("xcrun is not installed: this needs a Mac with Xcode") from error
    except subprocess.TimeoutExpired as error:
        raise SimulatorError(f"{command} gave no answer in {seconds} seconds") from error
    if done.returncode != 0:
        message: str = " ".join(line.strip() for line in done.stderr.splitlines() if line.strip())
        raise SimulatorError(f"{command} ended with {done.returncode}: {message or 'no message'}")
    return done.stdout


def boot(udid: str) -> None:
    """Boots the simulator when it is off, and waits until simctl says that it has started. The home screen shows a little later."""
    simctl("bootstatus", udid, "-b", seconds=BOOT_SECONDS)


def shut_down(udid: str) -> None:
    """Turns the simulator off. One that is off already is fine."""
    _allowing("current state: Shutdown", lambda: simctl("shutdown", udid))


def activate_pair(pair: str) -> None:
    """Makes the pair the active one. `simctl pair` may have done that already."""
    _allowing("already active", lambda: simctl("pair_activate", pair))


def _allowing(expected: str, action: Callable[[], object]) -> None:
    """Runs a call for which one failure means that there was nothing to do."""
    try:
        action()
    except SimulatorError as error:
        if expected not in str(error):
            raise


def list_devices() -> list[Device]:
    """Every simulator, also those whose system is gone."""
    found: list[Device] = []
    groups: Mapping[str, object] = _object(_listed("devices"), "devices")
    for runtime, group in groups.items():
        for item in _items(group, "devices"):
            found.append(
                Device(
                    udid=_text(item, "udid"),
                    name=_text(item, "name"),
                    state=_text(item, "state"),
                    device_type=str(item.get("deviceTypeIdentifier", "")),
                    runtime=runtime,
                    available=item.get("isAvailable") is True,
                )
            )
    return found


def list_runtimes() -> list[Runtime]:
    """The installed systems that can be used, the newest first. Versions are compared as numbers: 26.10 is after 26.9.

    Xcode can install a system twice, once for a single new model. The one that runs more models comes first, so that
    "iPhone" does not mean that model.
    """
    found: list[Runtime] = []
    for item in _items(_listed("runtimes"), "runtimes"):
        if item.get("isAvailable") is not True:
            continue
        kinds: tuple[DeviceType, ...] = tuple(
            DeviceType(_text(kind, "identifier"), _text(kind, "name"), str(kind.get("productFamily", "")))
            for kind in _items(item.get("supportedDeviceTypes", []), "supportedDeviceTypes")
        )
        found.append(Runtime(_text(item, "identifier"), _text(item, "name"), version_of(_text(item, "version")), kinds))
    return sorted(found, key=lambda runtime: (runtime.version, len(runtime.device_types)), reverse=True)


def list_pairs() -> dict[str, tuple[str, str]]:
    """Each pair's id with the watch and the phone in it."""
    pairs: Mapping[str, object] = _object(_listed("pairs"), "pairs")
    found: dict[str, tuple[str, str]] = {}
    for identifier, item in pairs.items():
        pair: Mapping[str, object] = _object(item, "a pair")
        found[identifier] = (_text(_object(pair.get("watch"), "a watch"), "udid"), _text(_object(pair.get("phone"), "a phone"), "udid"))
    return found


def version_of(text: str) -> tuple[int, ...]:
    """A version as numbers."""
    return tuple(int(part) for part in text.split(".") if part.isdigit())


def _listed(kind: str) -> object:
    text: str = simctl("list", kind, "-j")
    try:
        document: object = json.loads(text)
    except ValueError as error:
        raise SimulatorError(f"simctl list {kind} did not print JSON") from error
    return _object(document, f"simctl list {kind}").get(kind)


def _object(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise SimulatorError(f"simctl's JSON has no object where {where} should be")
    return value


def _items(value: object, where: str) -> Sequence[Mapping[str, object]]:
    if not isinstance(value, list):
        raise SimulatorError(f"simctl's JSON has no list where {where} should be")
    return [_object(item, where) for item in value]


def _text(item: Mapping[str, object], key: str) -> str:
    value: object = item.get(key)
    if not isinstance(value, str):
        raise SimulatorError(f'simctl\'s JSON lacks "{key}"')
    return value
