"""The state, read from the forms that `dumpsys` has on different phones."""

from __future__ import annotations

from typing import Final

import pytest
from uppercut_android_device import PhoneError
from uppercut_android_device.state import parse_state

AWAKE: Final[str] = "  mWakefulness=Awake\n  mKeyguardShowing=false\n"


@pytest.mark.parametrize(
    ("lines", "front"),
    [
        ("mCurrentFocus=Window{2f1 u0 com.a.b/com.a.b.Main}", "com.a.b"),
        ("mCurrentFocus=Window{2f1 u10 com.a.b/com.a.b.ui.Main$One}", "com.a.b"),
        ("mCurrentFocus=null", ""),
        ("mCurrentFocus=null\nmFocusedApp=null", ""),
        ("mCurrentFocus=Window{2f1 u0 NotificationShade}", "com.android.systemui"),
        (
            (
                "mCurrentFocus=Window{2f1 u0 Pop-Up Window}\n"
                "mFocusedApp=ActivityRecord{77 u0 com.a.b/.Main t9}"
            ),
            "com.a.b",
        ),
        (
            (
                "mCurrentFocus=Window{2f1 u0 com.other.chat}\n"
                "mFocusedApp=ActivityRecord{77 u0 com.a.b/.Main t9}"
            ),
            "com.other.chat",
        ),
        (
            "mCurrentFocus=null\nmFocusedApp=Token{1 ActivityRecord{77 u0 com.a.b/.Main t9}}",
            "com.a.b",
        ),
        (
            (
                "mCurrentFocus=Window{2f1 u0 Application Not Responding: com.a.b}\n"
                "mFocusedApp=ActivityRecord{77 u0 com.a.b/.Main t9}"
            ),
            "android",
        ),
    ],
)
def test_what_is_in_front(lines: str, front: str) -> None:
    assert parse_state(AWAKE + lines).front == front


@pytest.mark.parametrize("word", ["Asleep", "Dozing", "Dreaming"])
def test_a_dark_screen(word: str) -> None:
    assert not parse_state(f"mWakefulness={word}\nmKeyguardShowing=false").is_awake


def test_one_locked_display_is_a_locked_phone() -> None:
    assert parse_state(f"{AWAKE}  mKeyguardShowing=true\n").is_locked


@pytest.mark.parametrize("text", ["", "mWakefulness=Awake", "mKeyguardShowing=false"])
def test_a_missing_answer(text: str) -> None:
    with pytest.raises(PhoneError):
        parse_state(text)
