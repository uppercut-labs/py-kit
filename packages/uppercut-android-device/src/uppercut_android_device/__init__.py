"""Installs an app on one Android phone and drives it there over adb, then gives the phone back."""

from uppercut_android_device.errors import (
    AppNotInFront,
    NotOnScreen,
    PhoneError,
    PhoneInUse,
    PhoneLocked,
    PhoneLost,
    PhoneNotFound,
    PhoneUnavailable,
)
from uppercut_android_device.logs import LogLine
from uppercut_android_device.phone import Before, Phone, Started, connect
from uppercut_android_device.screen import Box, Node, Screen, Target
from uppercut_android_device.state import PhoneState

__all__: list[str] = [
    "AppNotInFront",
    "Before",
    "Box",
    "LogLine",
    "Node",
    "NotOnScreen",
    "Phone",
    "PhoneError",
    "PhoneInUse",
    "PhoneLocked",
    "PhoneLost",
    "PhoneNotFound",
    "PhoneState",
    "PhoneUnavailable",
    "Screen",
    "Started",
    "Target",
    "connect",
]
