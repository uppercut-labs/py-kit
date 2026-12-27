"""Lends a simulator to one job at a time and puts it back the way it was."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from . import settings as changes
from .choose import SETTLE_SECONDS, Model, find_or_create
from .records import Note, Slot, all_slots, state_folder
from .settings import Settings
from .simctl import SHUT_DOWN, Device, SimulatorError, activate_pair, boot, list_devices, list_pairs, shut_down, simctl

HELD_VARIABLE: Final[str] = "SIMULATOR_POOL_HELD"
LOOK_AGAIN_SECONDS: Final[float] = 0.5
SAY_AGAIN_SECONDS: Final[int] = 60


class BusyError(RuntimeError):
    """Every simulator of that name stayed in use for as long as the job wanted to wait."""


@dataclass(frozen=True)
class Request:
    """What a job wants. With `slots` above 1 there are more of the same, called NAME 2, NAME 3 and so on."""

    model: Model
    phone: Model | None = None
    settings: Settings = Settings()
    slots: int = 1
    wait: float | None = None
    keep_booted: bool = False
    throwaway: bool = False
    owner: str = ""
    settle: int = SETTLE_SECONDS


@dataclass(frozen=True)
class Lease:
    """A simulator that is yours until the `with` block ends. `phone` is there for a paired watch."""

    udid: str
    name: str
    phone: str | None
    handles: tuple[int, ...]
    held: str

    def environment(self) -> dict[str, str]:
        """What a command needs to know to use it."""
        found: dict[str, str] = {"SIMULATOR_UDID": self.udid, "SIMULATOR_NAME": self.name, HELD_VARIABLE: self.held}
        return {**found, "SIMULATOR_PHONE_UDID": self.phone} if self.phone is not None else found


def say(text: str) -> None:
    """Messages go to stderr, so stdout belongs to the command."""
    print(f"simulator-pool: {text}", file=sys.stderr, flush=True)


@contextmanager
def lease(request: Request, folder: Path | None = None, environment: Mapping[str, str] = os.environ) -> Iterator[Lease]:
    """Waits for a simulator, sets it up, and gives it back when the block ends, however it ends."""
    home: Path = folder or state_folder(environment)
    clean_up(home)
    slots: list[Slot] = _take(home, request, environment)
    try:
        yield _set_up(slots, request, environment)
    finally:
        # The phone was changed first, so it is put back last.
        for slot in reversed(slots):
            _give_back(slot)


def ensure(request: Request, folder: Path | None = None) -> list[Device]:
    """Finds or makes every simulator of a request without booting or changing one. For setting up a Mac."""
    home: Path = folder or state_folder()
    found: list[Device] = []
    for number in range(1, request.slots + 1):
        slots: list[Slot] = _slots(home, request, number)
        if not _try_all(slots):
            known: set[str | None] = {slot.read().udid for slot in slots}
            found += [device for device in list_devices() if device.udid in known]
            continue  # In use, so it is there already.
        try:
            devices: list[Device] = _find_all(slots, request)
            if request.phone is not None:
                _pair(watch=devices[1], phone=devices[0])
            found += devices
        finally:
            for slot in slots:
                slot.unlock()
    return found


def clean_up(folder: Path) -> None:
    """Puts right what jobs that died left behind on simulators nobody is using.

    One that is off keeps its note, and is put right before its next use: booting it only for that would take a minute.
    """
    for slot in all_slots(folder):
        note: Note = slot.read()
        if not (note.undo or note.throwaway) or not slot.try_lock():
            continue
        try:
            note = slot.read()
            if note.throwaway or (note.undo and _state(note.udid) != SHUT_DOWN):
                _put_right(slot, note)
        finally:
            slot.unlock()


def _slots(folder: Path, request: Request, number: int) -> list[Slot]:
    """The locks for one simulator. For a watch, the phone's comes first."""
    models: list[Model] = [request.phone, request.model] if request.phone is not None else [request.model]
    return [Slot(folder, _numbered(model.name, number)) for model in models]


def _numbered(name: str, number: int) -> str:
    return name if number == 1 else f"{name} {number}"


def _take(folder: Path, request: Request, environment: Mapping[str, str]) -> list[Slot]:
    if request.throwaway:
        own: str = f"{request.model.name} {os.getpid()}-{os.urandom(3).hex()}"
        slot: Slot = Slot(folder, own)
        slot.try_lock()
        return [slot]
    choices: list[list[Slot]] = [_slots(folder, request, number) for number in range(1, request.slots + 1)]
    held: list[str] = environment.get(HELD_VARIABLE, "").split(",")
    for slots in choices:
        for slot in slots:
            if slot.key in held:
                raise SimulatorError(f'this job has "{slot.name}" already: use $SIMULATOR_UDID instead of asking again')
    started: float = time.monotonic()
    said: float | None = None
    while True:
        for slots in choices:
            if _try_all(slots):
                return slots
        waited: float = time.monotonic() - started
        if request.wait is not None and waited >= request.wait:
            raise BusyError(f"{request.model.name} was still in use after {round(waited)}s: {_holders(choices)}")
        if said is None or time.monotonic() - said >= SAY_AGAIN_SECONDS:
            say(f"waiting for {request.model.name}: {_holders(choices)}")
            said = time.monotonic()
        time.sleep(LOOK_AGAIN_SECONDS)


def _try_all(slots: Sequence[Slot]) -> bool:
    """Takes all of the locks or none. It never waits for one while it holds another, so two jobs cannot block each other."""
    for index, slot in enumerate(slots):
        if not slot.try_lock():
            for taken in slots[:index]:
                taken.unlock()
            return False
    return True


def _holders(choices: Sequence[Sequence[Slot]]) -> str:
    notes: list[Note] = [slot.read() for slots in choices for slot in slots if slot.is_held()]
    return "; ".join(f"{note.name} is with {note.holder or 'a job that is starting'}{f' since {note.since}' if note.since else ''}" for note in notes)


def _set_up(slots: Sequence[Slot], request: Request, environment: Mapping[str, str]) -> Lease:
    owner: str = f"{request.owner + ', ' if request.owner else ''}pid {os.getpid()}"
    since: str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    for slot in slots:
        note: Note = slot.read()
        if note.undo:
            _put_right(slot, note)
        slot.write(replace(slot.read(), holder=owner, since=since, throwaway=request.throwaway))
    devices: list[Device] = _find_all(slots, request)
    changes.check(request.settings, devices)
    for slot, device in zip(slots, devices):
        if request.settings.turns_off(device) and not slot.read().made:
            raise SimulatorError(
                f'"{device.name}" was not made by the pool, so it is not turned off, which --erase and the appearance of a TV need. '
                "Use a name of your own for the pool"
            )
    if request.phone is not None:
        _pair(watch=devices[1], phone=devices[0])
    for slot, device in zip(slots, devices):
        _start(slot, device, request, is_phone=device is not devices[-1])
    held: str = ",".join(filter(None, [environment.get(HELD_VARIABLE, ""), *(slot.key for slot in slots)]))
    phone: str | None = devices[0].udid if request.phone is not None else None
    return Lease(devices[-1].udid, devices[-1].name, phone, tuple(slot.handle for slot in slots), held)


def _find_all(slots: Sequence[Slot], request: Request) -> list[Device]:
    models: list[Model] = [request.phone, request.model] if request.phone is not None else [request.model]
    settle: int = 0 if request.throwaway else request.settle
    return [find_or_create(slot, model, settle, say) for slot, model in zip(slots, models)]


def _pair(watch: Device, phone: Device) -> None:
    if (watch.udid, phone.udid) not in list_pairs().values():
        activate_pair(simctl("pair", watch.udid, phone.udid).strip())


def _start(slot: Slot, device: Device, request: Request, is_phone: bool) -> None:
    def before(undo: list[str]) -> None:
        note: Note = slot.read()
        note.undo.insert(0, undo)
        slot.write(note)

    if device.is_shut_down and not request.keep_booted and not request.throwaway:
        if slot.read().made:
            before(["shutdown", device.udid])
        else:
            say(f"{slot.name} was not made by the pool, so it stays on afterwards")
    if request.settings.erase:
        shut_down(device.udid)
        simctl("erase", device.udid)
    boot(device.udid)
    # Apps and permissions are for the simulator that was asked for, not for the phone that comes with a watch.
    changes.apply(device, replace(request.settings, install=(), grant=()) if is_phone else request.settings, before)


def _give_back(slot: Slot) -> None:
    try:
        _put_back(slot, slot.read())
    except SimulatorError as error:
        say(f"{slot.name} could not be put back, the next job will try again: {error}")
    finally:
        slot.unlock()


def _put_right(slot: Slot, note: Note) -> None:
    """Puts back what a job left that died, and turns the simulator on for it when that is needed."""
    say(f"{slot.name} was left as it was by {note.holder or 'a job'}, which did not end well. Putting it back")
    if note.throwaway and note.udid is None:
        # The job died while simctl made it. Nobody else uses the name, because it has a random part.
        note.udid = next((device.udid for device in list_devices() if device.name == note.name), None)
    was_off: bool = not note.throwaway and _state(note.udid) == SHUT_DOWN
    if was_off and note.udid is not None:
        boot(note.udid)
    _put_back(slot, note)
    if was_off and note.made and note.udid is not None:
        shut_down(note.udid)


def _put_back(slot: Slot, note: Note) -> None:
    """Undoes what the note says, latest first. What fails, or needs a simulator that is off, stays for the next job."""
    state: str | None = _state(note.udid)
    calls: list[list[str]] = note.undo
    if state is None:
        calls = []  # The simulator is gone, and what was changed on it too.
    elif note.throwaway and note.udid is not None:
        calls = [["delete", note.udid]]
    left: list[list[str]] = []
    for call in calls:
        if state == SHUT_DOWN and call[0] not in ("shutdown", "delete"):
            left.append(call)
            continue
        try:
            _undo(call)
        except SimulatorError as error:
            say(f"{slot.name}: {error}")
            left.append(call)
    note.undo, note.holder, note.since = left, None, None
    if note.throwaway and not left:
        slot.forget()
    else:
        slot.write(note)


def _undo(call: list[str]) -> None:
    if call[0] in ("shutdown", "delete"):
        shut_down(call[1])
    if call[0] != "shutdown":
        simctl(*call)


def _state(udid: str | None) -> str | None:
    """The simulator's state, or None when it no longer exists."""
    return next((device.state for device in list_devices() if device.udid == udid), None)
