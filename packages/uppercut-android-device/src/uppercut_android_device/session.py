"""The note that a phone is borrowed, so separate commands can share one borrowed phone."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, TypeAlias

from uppercut_android_device.errors import PhoneError, PhoneInUse

JsonObject: TypeAlias = dict[str, object]
TEXTS: Final[tuple[str, ...]] = ("serial", "number", "package", "by", "since")
FORGET: Final[str] = "Look at the phone, then run `android-device give-back --forget`"
FLAGS: Final[tuple[str, ...]] = ("was_awake", "was_running")


@dataclass(frozen=True)
class Session:
    """Which phone is borrowed, for which app, by whom, since when, and how it was.

    `serial` is where adb reaches it and `number` its own serial number, which stays with the
    phone when another one gets its address.
    """

    serial: str
    number: str
    package: str
    by: str
    since: str
    was_awake: bool
    was_running: bool


def default_file() -> Path:
    if sys.platform == "win32":
        local: str = os.environ.get("LOCALAPPDATA", "")
        folder: Path = Path(local) if local else Path.home() / "AppData" / "Local"
        return folder / "android-device" / "session.json"
    state: str = os.environ.get("XDG_STATE_HOME", "")
    base: Path = Path(state) if state else Path.home() / ".local" / "state"
    return base / "android-device" / "session.json"


def reserve(file: Path, by: str) -> str:
    """Takes the note for `by` and returns the time, or raises PhoneInUse when somebody has it."""
    file.parent.mkdir(parents=True, exist_ok=True)
    since: str = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        # Creating the file is what decides between two that ask at once.
        with file.open("x", encoding="utf-8") as note:
            json.dump({"by": by, "since": since}, note)
    except FileExistsError as error:
        raise PhoneInUse(f"the phone is borrowed {_holder(file)}") from error
    return since


def save(file: Path, session: Session) -> None:
    file.write_text(json.dumps(asdict(session), indent=2) + "\n", encoding="utf-8")


def load(file: Path) -> Session:
    """The borrowed phone, or a PhoneError when none is."""
    try:
        content: object = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise PhoneError("no phone is borrowed. Start with `android-device borrow`") from error
    except ValueError as error:
        raise PhoneError(f"{file} is damaged. {FORGET}") from error
    if not isinstance(content, dict):
        raise PhoneError(f"{file} is damaged. {FORGET}")
    texts: list[object] = [content.get(key) for key in TEXTS]
    flags: list[object] = [content.get(key) for key in FLAGS]
    if not all(isinstance(text, str) for text in texts) or not all(
        isinstance(flag, bool) for flag in flags
    ):
        raise PhoneError(f"the phone is still being borrowed {_holder(file)}")
    return Session(
        serial=str(texts[0]),
        number=str(texts[1]),
        package=str(texts[2]),
        by=str(texts[3]),
        since=str(texts[4]),
        was_awake=flags[0] is True,
        was_running=flags[1] is True,
    )


def release(file: Path) -> None:
    file.unlink(missing_ok=True)


def forget(file: Path) -> None:
    """Clears the note whatever it holds, also one that a killed `borrow` left half written."""
    try:
        file.unlink()
    except FileNotFoundError as error:
        raise PhoneError("no phone is borrowed") from error


def _holder(file: Path) -> str:
    try:
        content: object = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        content = None
    if not isinstance(content, dict):
        return f"(see {file}). {FORGET}"
    # The phone is written down last, so without it there is nothing to give back.
    command: str = "give-back" if "serial" in content else "give-back --forget"
    return (
        f"by {content.get('by')} since {content.get('since')}. If that run is over, run"
        f" `android-device {command}` first"
    )
