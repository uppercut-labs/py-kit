"""Whether the phone is awake, locked, and what is in front, from the text of `dumpsys`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from uppercut_android_device.errors import PhoneError

SYSTEM_UI: Final[str] = "com.android.systemui"
# One trip to the phone for all of it. Each part ends well when it finds nothing.
STATE_COMMAND: Final[str] = (
    "dumpsys power | grep mWakefulness=;"
    " dumpsys activity activities | grep -E 'KeyguardShowing=';"
    " dumpsys window | grep -E 'mCurrentFocus=|mFocusedApp=';"
    " dumpsys window windows | grep -A40 'NotificationShade}' | grep -m1 isVisible=;"
    " true"
)
WAKEFULNESS: Final[re.Pattern[str]] = re.compile(r"mWakefulness=(\w+)")
KEYGUARD: Final[re.Pattern[str]] = re.compile(r"KeyguardShowing=(true|false)")
FOCUS: Final[re.Pattern[str]] = re.compile(r"mCurrentFocus=Window\{\S+ u\d+ ([^}]+)\}")
FOCUSED_APP: Final[re.Pattern[str]] = re.compile(
    r"mFocusedApp=.*?ActivityRecord\{\S+ u\d+ ([^/\s]+)/"
)
# Android's own message about an app that crashed or hangs. Its title ends with the app's name.
ERROR_WINDOWS: Final[tuple[str, ...]] = ("Application Error", "Application Not Responding")
PACKAGE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", re.ASCII)
SHADE: Final[re.Pattern[str]] = re.compile(r"isVisible=(true|false)")


@dataclass(frozen=True)
class PhoneState:
    """What the phone shows. `front` is a package name, or empty when nothing has the focus."""

    is_awake: bool
    is_locked: bool
    is_covered: bool
    front: str


def parse_state(text: str) -> PhoneState:
    """Reads the output of STATE_COMMAND. A phone that does not say is never taken as unlocked."""
    wakefulness: re.Match[str] | None = WAKEFULNESS.search(text)
    keyguard: list[str] = KEYGUARD.findall(text)
    if wakefulness is None or not keyguard:
        raise PhoneError("the phone does not say whether it is awake and unlocked")
    shade: re.Match[str] | None = SHADE.search(text)
    return PhoneState(
        is_awake=wakefulness[1] == "Awake",
        is_locked="true" in keyguard,
        is_covered=shade is not None and shade[1] == "true",
        front=_front(text),
    )


def _front(text: str) -> str:
    window: re.Match[str] | None = FOCUS.search(text)
    if window is not None:
        if "/" in window[1]:
            return window[1].split("/")[0]
        if window[1] in ("NotificationShade", "StatusBar"):
            return SYSTEM_UI
        if window[1].startswith(ERROR_WINDOWS):
            return "android"
        # A window without a title of its own, such as another app's bubble, is named by its app.
        if PACKAGE.fullmatch(window[1]):
            return window[1]
    # A menu or a pop-up has a name without a package. The app under it has one.
    app: re.Match[str] | None = FOCUSED_APP.search(text)
    return "" if app is None else app[1]
