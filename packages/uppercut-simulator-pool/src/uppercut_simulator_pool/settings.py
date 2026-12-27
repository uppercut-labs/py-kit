"""Sets a simulator's clock, appearance, text size, contrast and permissions, and notes how each was before."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .simctl import Device, SimulatorError, boot, shut_down, simctl

STATUS_BAR: Final[tuple[str, ...]] = (
    *("--dataNetwork", "wifi", "--wifiMode", "active", "--wifiBars", "3"),
    *("--cellularMode", "active", "--cellularBars", "4"),
    *("--batteryState", "charged", "--batteryLevel", "100"),
)
# `simctl ui appearance` fails on Apple TV. The value is kept here, and read when the system starts.
TV_STYLE: Final[tuple[str, str]] = ("com.apple.uikitservices.userInterfaceStyleMode", "UserInterfaceStyleMode")
TV_STYLES: Final[dict[str, str]] = {"light": "1", "dark": "2"}
NOT_A_VALUE: Final[frozenset[str]] = frozenset({"", "unsupported", "unknown"})


@dataclass(frozen=True)
class Settings:
    """What a job wants its simulator to look like. What is None or empty stays as it is."""

    time: str | None = None
    appearance: str | None = None
    text_size: str | None = None
    contrast: bool | None = None
    install: tuple[Path, ...] = ()
    grant: tuple[tuple[str, str], ...] = ()
    erase: bool = False

    @property
    def needs_ios(self) -> bool:
        """Whether something was asked that only an iPhone or iPad simulator can do."""
        return self.time is not None or self.text_size is not None or self.contrast is not None

    def turns_off(self, device: Device) -> bool:
        """Whether this wish cannot be met without turning the simulator off."""
        return self.erase or (self.appearance is not None and _is(device, "tvOS"))


def check(settings: Settings, devices: list[Device]) -> None:
    """Refuses, before anything is changed, what none of these simulators can do."""
    if settings.needs_ios and not any(_is(device, "iOS") for device in devices):
        raise SimulatorError("only an iPhone or iPad simulator has a status bar, a text size and a contrast to set")
    if settings.appearance is not None and not any(_is(device, "iOS") or _is(device, "tvOS") for device in devices):
        raise SimulatorError("only iPhone, iPad and Apple TV simulators have an appearance to set")
    for app in settings.install:
        if not app.is_dir():
            raise SimulatorError(f"there is no app at {app}")


def apply(device: Device, settings: Settings, before: Callable[[list[str]], None]) -> None:
    """Changes a booted simulator. `before` gets the simctl call that undoes a change, before the change is made."""
    if _is(device, "iOS"):
        if settings.appearance is not None:
            _set_ui(device.udid, "appearance", settings.appearance, before)
        if settings.text_size is not None:
            _set_ui(device.udid, "content_size", settings.text_size, before)
        if settings.contrast is not None:
            _set_ui(device.udid, "increase_contrast", "enabled" if settings.contrast else "disabled", before)
        if settings.time is not None:
            before(["status_bar", device.udid, "clear"])
            simctl("status_bar", device.udid, "override", "--time", settings.time, *STATUS_BAR)
    elif _is(device, "tvOS") and settings.appearance is not None:
        _set_tv_style(device.udid, TV_STYLES[settings.appearance], before)
    for app in settings.install:
        simctl("install", device.udid, str(app))
    for bundle, service in settings.grant:
        before(["privacy", device.udid, "reset", service, bundle])
        simctl("privacy", device.udid, "grant", service, bundle)


def _is(device: Device, system: str) -> bool:
    return f".{system}-" in device.runtime


def _set_ui(udid: str, option: str, value: str, before: Callable[[list[str]], None]) -> None:
    previous: str = simctl("ui", udid, option).strip()
    if previous == value:
        return
    if previous not in NOT_A_VALUE:
        before(["ui", udid, option, previous])
    simctl("ui", udid, option, value)


def _set_tv_style(udid: str, value: str, before: Callable[[list[str]], None]) -> None:
    try:
        previous: str = simctl("spawn", udid, "defaults", "read", *TV_STYLE).strip()
    except SimulatorError:
        previous = ""  # Never set.
    if previous == value:
        return
    before(["spawn", udid, "defaults", *(("write", *TV_STYLE, "-int", previous) if previous else ("delete", *TV_STYLE))])
    simctl("spawn", udid, "defaults", "write", *TV_STYLE, "-int", value)
    shut_down(udid)
    boot(udid)
