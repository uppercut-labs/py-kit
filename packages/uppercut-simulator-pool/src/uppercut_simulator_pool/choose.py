"""Which simulator a request means: the model, the installed system, and the one that has the name already."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from .records import Note, Slot
from .simctl import UDID, Device, DeviceType, Runtime, SimulatorError, list_devices, list_runtimes, simctl, version_of

LATEST: Final[str] = "latest"
SETTLE_SECONDS: Final[int] = 60
LOOK_SECONDS: Final[int] = 5


@dataclass(frozen=True)
class Model:
    """What a job asks for. `device` is a model such as "iPhone 17", or a family such as "iPhone" for its first model."""

    name: str
    device: str
    runtime: str = LATEST


def find_or_create(slot: Slot, model: Model, settle: int = SETTLE_SECONDS, say: Callable[[str], None] = print) -> Device:
    """The simulator with the slot's name. Call it with the slot's lock held.

    simctl can leave out simulators for a while after its service starts, above all on a slow disk or a busy Mac. So one that
    is not listed is looked for again for `settle` seconds before a new one is made. Otherwise the Mac ends up with two.
    """
    note: Note = slot.read()
    wait_until: float = time.monotonic() + settle
    device: Device | None = _find(slot.name, model, note)
    while device is None and time.monotonic() < wait_until:
        say(f"{slot.name} is not listed, looking again for {max(1, round(wait_until - time.monotonic()))}s")
        time.sleep(min(LOOK_SECONDS, max(0.1, wait_until - time.monotonic())))
        device = _find(slot.name, model, note)
    made: bool = device is None
    if device is None:
        device = _create(slot.name, model)
        say(f"made {slot.name}, {device.device_type.rsplit('.', 1)[-1]} with {device.runtime.rsplit('.', 1)[-1]}: {device.udid}")
    if note.udid != device.udid:
        note.udid, note.made = device.udid, made
        slot.write(note)
    return device


def _find(name: str, model: Model, note: Note) -> Device | None:
    named: list[Device] = [device for device in list_devices() if device.name == name]
    usable: list[Device] = [device for device in named if device.available]
    if len(usable) > 1:
        known: str = "\n".join(f"  {device.udid} {device.runtime.rsplit('.', 1)[-1]} {device.state}" for device in usable)
        raise SimulatorError(f'{len(usable)} simulators are named "{name}". Delete all but one:\n{known}')
    if usable:
        _check_fits(usable[0], model)
        return usable[0]
    for device in named:
        # Its system was removed from the Mac. One that the pool made is replaced, another one is left alone.
        if note.made and device.udid == note.udid:
            simctl("delete", device.udid)
    return None


def _check_fits(device: Device, model: Model) -> None:
    kinds: dict[str, DeviceType] = {kind.identifier: kind for runtime in list_runtimes() for kind in runtime.device_types}
    kind: DeviceType | None = kinds.get(device.device_type)
    if not _is_model(device.device_type, kind, model.device):
        raise SimulatorError(f'"{device.name}" is {kind.name if kind else device.device_type}, not {model.device}: {device.udid}')
    if model.runtime == LATEST:
        return
    runtime: Runtime | None = next((item for item in list_runtimes() if item.identifier == device.runtime), None)
    if runtime is None or not _is_version(runtime, model.runtime):
        raise SimulatorError(f'"{device.name}" has {runtime.name if runtime else device.runtime}, not {model.runtime}: {device.udid}')


def _create(name: str, model: Model) -> Device:
    kind, runtime = choose(list_runtimes(), model)
    printed: str = simctl("create", name, kind.identifier, runtime.identifier).strip()
    if not UDID.fullmatch(printed):
        raise SimulatorError(f"simctl create printed no id: {printed!r}")
    return Device(udid=printed, name=name, state="Shutdown", device_type=kind.identifier, runtime=runtime.identifier, available=True)


def choose(runtimes: Sequence[Runtime], model: Model) -> tuple[DeviceType, Runtime]:
    """The model and the newest installed system that runs it. `runtimes` has the newest first."""
    fitting: list[Runtime] = [runtime for runtime in runtimes if model.runtime == LATEST or _is_version(runtime, model.runtime)]
    for runtime in fitting:
        for kind in runtime.device_types:
            if _is_model(kind.identifier, kind, model.device):
                return kind, runtime
    installed: str = ", ".join(runtime.name for runtime in runtimes) or "none"
    raise SimulatorError(f"no installed system runs {model.device}{'' if model.runtime == LATEST else f' on {model.runtime}'}. Installed: {installed}")


def _is_model(identifier: str, kind: DeviceType | None, wanted: str) -> bool:
    """Whether a model is the one asked for: by its id, the end of its id, its name or its family, in any case."""
    names: set[str] = {identifier, identifier.rsplit(".", 1)[-1]} | ({kind.name, kind.family} if kind else set())
    return wanted.casefold() in {name.casefold() for name in names}


def _is_version(runtime: Runtime, wanted: str) -> bool:
    """Whether "26" or "26.4" describes the system."""
    version: tuple[int, ...] = version_of(wanted)
    return bool(version) and runtime.version[: len(version)] == version
