"""The package on a stand-in phone, with both the small adb and the real one."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Final

import pytest
from uppercut_android_device import (
    AppNotInFront,
    Before,
    NotOnScreen,
    Phone,
    PhoneError,
    PhoneInUse,
    PhoneLocked,
    PhoneState,
    Started,
    Target,
)
from uppercut_android_device import (
    phone as phone_module,
)

from .conftest import APP, HOME_APP, StandIn, apk
from .stand_in.phone_tools import PhoneFile, Thing

PROMPT: Final[str] = "com.google.android.permissioncontroller"


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(phone_module, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(phone_module, "OWNER_POLL_SECONDS", 0.05)
    monkeypatch.setattr(phone_module, "START_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(phone_module, "WAKE_WAIT_SECONDS", 0.3)


def change(stand_in: StandIn, **changes: object) -> None:
    content: dict[str, object] = {**stand_in.read(), **changes}
    stand_in.write(content)  # type: ignore[arg-type]  # a test names real fields


def open_app(stand_in: StandIn, screen: str = "main") -> None:
    content: PhoneFile = stand_in.read()
    content["front"] = APP
    content["screen"] = screen
    content["packages"][APP]["running"] = True
    stand_in.write(content)


# State


def test_reads_the_state(phone: Phone, stand_in: StandIn) -> None:
    assert phone.state() == PhoneState(True, False, False, HOME_APP)
    change(stand_in, wakefulness="Dozing", front="")
    assert phone.state() == PhoneState(False, False, False, "")
    change(stand_in, wakefulness="Awake", front=APP, pop_up=True)
    assert phone.state().front == APP


def test_a_phone_that_does_not_say_is_not_unlocked(phone: Phone, stand_in: StandIn) -> None:
    (stand_in.folder / "bin" / "dumpsys").write_text("#!/bin/sh\necho nothing\n", encoding="utf-8")
    with pytest.raises(PhoneError, match="does not say"):
        phone.state()


# Borrowing and giving back


def test_a_whole_run_leaves_the_phone_as_it_was(
    phone: Phone, stand_in: StandIn, tmp_path: Path
) -> None:
    change(stand_in, wakefulness="Dozing", front="")
    with phone.borrow():
        phone.install(apk(tmp_path))
        started: Started = phone.launch()
        assert started.total_ms == 412
        phone.tap(Target("new note"))
        phone.wait_for(Target("Write here"))
    after: PhoneFile = stand_in.read()
    assert after["wakefulness"] == "Dozing"
    assert after["front"] == ""
    assert not after["packages"][APP]["running"]
    assert after["packages"][APP]["version"] == 6
    # Nobody pressed Home, cleared the log, or changed a setting.
    assert [call for call in after["calls"] if not call.startswith("cmd package install")] == [
        "input keyevent KEYCODE_WAKEUP",
        f"am force-stop {APP}",
        f"am start -W -n {APP}/.Main",
        "input tap 240 260",
        f"am force-stop {APP}",
        "input keyevent KEYCODE_SLEEP",
    ]


def test_it_is_given_back_after_a_failure_too(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, wakefulness="Dozing")
    with pytest.raises(NotOnScreen), phone.borrow():
        phone.launch()
        phone.tap(Target("No such thing"), wait_seconds=0)
    assert stand_in.read()["wakefulness"] == "Dozing"
    assert stand_in.read()["front"] == HOME_APP


def test_an_app_that_ran_before_goes_on(phone: Phone, stand_in: StandIn) -> None:
    content: PhoneFile = stand_in.read()
    content["packages"][APP]["running"] = True
    stand_in.write(content)
    with phone.borrow():
        phone.launch(is_fresh=False)
    after: PhoneFile = stand_in.read()
    assert after["packages"][APP]["running"]
    assert after["front"] == HOME_APP


def test_an_app_that_must_stay_reachable_is_not_stopped(phone: Phone, stand_in: StandIn) -> None:
    with phone.borrow(keep_app=True):
        phone.launch()
    assert stand_in.read()["packages"][APP]["running"]
    assert stand_in.calls[-1] == "input keyevent KEYCODE_HOME"


def test_a_phone_its_owner_picked_up_is_left_alone(phone: Phone, stand_in: StandIn) -> None:
    before: Before = Before(was_awake=False, was_running=False)
    change(stand_in, front="com.other")
    said: str = phone.give_back(before)
    assert "the screen stays on, because com.other is open" in said
    assert stand_in.calls == []


def test_waits_for_the_owner(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, front="com.other")
    with pytest.raises(PhoneInUse, match=r"com\.other is open"):
        phone.begin()
    heard: list[str] = []

    def put_it_down(reason: str) -> None:
        heard.append(reason)
        change(stand_in, front=HOME_APP)

    assert phone.begin(wait_seconds=30, tell=put_it_down) == Before(True, False)
    assert len(heard) == 1
    # The app itself, open on a lit screen, is its owner using it.
    open_app(stand_in)
    with pytest.raises(PhoneInUse, match=APP):
        phone.begin()
    assert stand_in.calls == []


def test_an_app_that_is_no_home_screen(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, front="com.android.settings")
    with pytest.raises(PhoneInUse):
        phone.begin()


def test_a_locked_phone(phone: Phone, stand_in: StandIn, tmp_path: Path) -> None:
    change(stand_in, locked=True, wakefulness="Dozing")
    with pytest.raises(PhoneLocked):
        phone.begin()
    before: Before = phone.begin(allow_locked=True)
    phone.install(apk(tmp_path))
    with pytest.raises(PhoneLocked):
        phone.launch()
    assert stand_in.read()["wakefulness"] == "Dozing"
    assert "am start" not in " ".join(stand_in.calls)
    assert phone.give_back(before) == "nothing had changed"


# Installing and starting


@pytest.mark.parametrize(
    ("signer", "version", "reason"),
    [("debug", 6, "signed with another key"), ("release", 4, "on the phone is newer")],
)
def test_a_refused_install_never_uninstalls(
    phone: Phone, stand_in: StandIn, tmp_path: Path, signer: str, version: int, reason: str
) -> None:
    with pytest.raises(PhoneError, match=reason):
        phone.install(apk(tmp_path, signer=signer, version=version))
    assert stand_in.read()["packages"][APP]["version"] == 5
    assert "uninstall" not in " ".join(stand_in.calls)


def test_an_apk_of_another_app(phone: Phone, stand_in: StandIn, tmp_path: Path) -> None:
    content: PhoneFile = stand_in.read()
    del content["packages"][APP]
    stand_in.write(content)
    with pytest.raises(PhoneError, match=f"not {APP}"):
        phone.install(apk(tmp_path, package="com.example.third"))
    with pytest.raises(PhoneError, match="no icon"):
        phone.launch()


def test_an_apk_of_another_app_beside_ours(phone: Phone, tmp_path: Path) -> None:
    with pytest.raises(PhoneError, match=f"not {APP}: another app is on"):
        phone.install(apk(tmp_path, package="com.example.third"))
    phone.install(apk(tmp_path))
    phone.install(apk(tmp_path))


def test_an_apk_whose_name_starts_with_a_dash(
    phone: Phone, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apk(tmp_path).rename(tmp_path / "-t.apk")
    monkeypatch.chdir(tmp_path)
    phone.install(Path("-t.apk"))


def test_an_activity_of_another_app(phone: Phone, stand_in: StandIn) -> None:
    for activity in ("com.example.notes.debug/.Main", "com.android.settings/.Settings"):
        with pytest.raises(ValueError, match="part of another app"):
            phone.launch(activity)
    assert stand_in.calls == []
    phone.launch(f"{APP}/.Main")


def test_no_install_over_what_the_owner_does(
    phone: Phone, stand_in: StandIn, tmp_path: Path
) -> None:
    change(stand_in, front="com.other")
    with pytest.raises(PhoneInUse):
        phone.install(apk(tmp_path))
    with pytest.raises(PhoneInUse):
        phone.launch()
    with pytest.raises(PhoneError, match="there is no file"):
        phone.install(tmp_path / "missing.apk")
    assert stand_in.calls == []


def test_a_start_that_fails_with_status_0(phone: Phone, stand_in: StandIn) -> None:
    with pytest.raises(PhoneError, match="does not exist"):
        phone.launch(".Wrong")
    change(stand_in, start_fails="Status: timeout\nLaunchState: UNKNOWN\nComplete")
    with pytest.raises(PhoneError, match="timeout"):
        phone.launch()


def test_a_link_reaches_the_phone_in_one_piece(phone: Phone, stand_in: StandIn) -> None:
    link: str = "notes://open?a=1&b=it's $HOME"
    phone.launch(link=link, is_fresh=False)
    assert stand_in.calls[-1] == f"am start -W -a android.intent.action.VIEW -d {link} {APP}"


# Pressing


def test_taps_by_text(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    assert phone.tap(Target(part="TOM'S")).label == "Tom's \u00e9t\u00e9 & <b>"
    phone.tap(Target(resource_id="title"))
    phone.tap(Target(resource_id=f"{APP}:id/title"))
    assert stand_in.calls == ["input tap 540 460"] * 3


def test_several_of_the_same(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    with pytest.raises(NotOnScreen, match=r"2 times, at \(270, 650\), \(790, 650\)"):
        phone.tap(Target("Delete"))
    assert stand_in.calls == []
    phone.tap(Target("Delete"), index=1)
    assert stand_in.read()["screen"] == "gone"
    change(stand_in, screen="main")
    with pytest.raises(NotOnScreen, match="not at 2"):
        phone.tap(Target("Delete"), index=2)


@pytest.mark.parametrize("text", ["Folded", "Someone else's", "Nothing", "Sync"])
def test_what_cannot_be_pressed(phone: Phone, stand_in: StandIn, text: str) -> None:
    open_app(stand_in)
    with pytest.raises(NotOnScreen):
        phone.tap(Target(text), wait_seconds=0)
    assert stand_in.calls == []


@pytest.mark.parametrize("front", ["com.other", f"{APP}.debug", "", HOME_APP])
def test_no_other_app_is_ever_touched(
    phone: Phone, stand_in: StandIn, tmp_path: Path, front: str
) -> None:
    change(stand_in, front=front)
    picture: Path = tmp_path / "shot.png"
    with pytest.raises(AppNotInFront):
        phone.tap_at(10, 10)
    with pytest.raises(AppNotInFront):
        phone.swipe((1, 1), (2, 2))
    with pytest.raises(AppNotInFront):
        phone.press("BACK")
    with pytest.raises(AppNotInFront):
        phone.type_text("hello")
    with pytest.raises(AppNotInFront):
        phone.screenshot(picture)
    assert stand_in.calls == []
    assert not picture.exists()


def test_another_app_has_a_bubble_over_ours(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    change(stand_in, bubble="com.other.chat")
    with pytest.raises(AppNotInFront, match=r"com\.other\.chat is in front"):
        phone.tap(Target("New note"))
    assert stand_in.calls == []


def test_a_notification_over_the_app(
    phone: Phone, stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_app(stand_in)
    change(stand_in, shade_reads=3)
    phone.tap_at(10, 10)
    assert stand_in.read()["shade_reads"] == 0
    change(stand_in, shade_reads=1000)
    monkeypatch.setattr(phone_module, "BANNER_WAIT_SECONDS", 0.2)
    with pytest.raises(AppNotInFront, match="notification"):
        phone.tap_at(10, 10)
    assert len(stand_in.calls) == 1


def test_a_permission_question(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    content: PhoneFile = stand_in.read()
    content["screens"]["main"] = [
        {"box": [0, 0, 1080, 2400], "package": PROMPT, "goes_to": "note"},
        {"box": [100, 1200, 980, 1300], "text": "Allow", "package": PROMPT, "goes_to": "note"},
    ]
    content["front"] = PROMPT
    stand_in.write(content)
    with pytest.raises(NotOnScreen):
        phone.tap(Target("Allow"), wait_seconds=0)
    assert stand_in.calls == []
    phone.tap(Target("Allow"), is_prompt=True)
    assert stand_in.calls == ["input tap 540 1250"]


def test_android_says_the_app_stopped(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    content: PhoneFile = stand_in.read()
    content["screens"]["main"] = [
        {"box": [0, 0, 1080, 900], "text": "Notes keeps stopping", "id": "android:id/alertTitle"},
        {"box": [0, 900, 1080, 1000], "text": "Close app", "id": "android:id/aerr_close"},
    ]
    stand_in.write(content)
    with pytest.raises(AppNotInFront, match="Notes keeps stopping"):
        phone.tap(Target("Close app"))
    assert stand_in.calls == []


def test_text_and_keys(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    phone.type_text('it\'s 5 > 4; $HOME `x` "q" & more')
    phone.press("ENTER")
    phone.press("KEYCODE_BACK")
    assert stand_in.calls == [
        'input text it\'s%s5%s>%s4;%s$HOME%s`x`%s"q"%s&%smore',
        "input keyevent KEYCODE_ENTER",
        "input keyevent KEYCODE_BACK",
    ]
    for text in ("", "\u00e9t\u00e9", "100%save", "two\nlines"):
        with pytest.raises(ValueError, match="plain ASCII"):
            phone.type_text(text)
    with pytest.raises(ValueError, match="name of a key"):
        phone.press("BACK; reboot")


def test_scrolls_a_long_list(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    content: PhoneFile = stand_in.read()
    rows: list[Thing] = [
        {"box": [0, 200 + 300 * row, 1080, 500 + 300 * row], "text": f"Row {row}", "id": "row"}
        for row in range(20)
    ]
    content["screens"]["main"] = [
        {"box": [0, 0, 1080, 2400]},
        {"box": [0, 200, 1080, 2200], "scrollable": True},
        *rows,
    ]
    stand_in.write(content)
    phone.scroll_to(Target("Row 15"))
    assert 200 <= phone.find(Target("Row 15"))[0].box.top <= 1900
    phone.scroll_to(Target("Row 0"), direction="up")
    with pytest.raises(NotOnScreen, match="did not come up"):
        phone.scroll_to(Target("Row 99"), max_swipes=30)
    # It stopped at the end of the list, and did not use up its swipes.
    assert len(stand_in.calls) < 20


# Looking


def test_a_screen_that_moves_is_asked_again(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    change(stand_in, busy_dumps=2)
    assert phone.find(Target("New note"))
    change(stand_in, busy_dumps=100)
    with pytest.raises(PhoneError, match="could not describe"):
        phone.screen()


def test_a_screenshot_without_the_status_bar(
    phone: Phone, stand_in: StandIn, tmp_path: Path
) -> None:
    open_app(stand_in)
    whole: Path = tmp_path / "whole.png"
    cropped: Path = tmp_path / "cropped.png"
    phone.screenshot(whole)
    phone.screenshot(cropped, crop=10)
    assert int.from_bytes(whole.read_bytes()[20:24], "big") == 80
    assert int.from_bytes(cropped.read_bytes()[20:24], "big") == 70
    with pytest.raises(PhoneError, match="cannot be cut"):
        phone.screenshot(tmp_path / "none.png", crop=80)


def test_a_picture_cut_short_is_not_saved(phone: Phone, stand_in: StandIn, tmp_path: Path) -> None:
    open_app(stand_in)
    real: Path = stand_in.folder / "bin" / "screencap"
    real.rename(real.with_name("screencap-whole"))
    real.write_text("#!/bin/sh\nscreencap-whole | head -c 60\n", encoding="utf-8")
    real.chmod(0o755)
    with pytest.raises(PhoneError, match="no whole picture"):
        phone.screenshot(tmp_path / "shot.png")
    assert not (tmp_path / "shot.png").exists()


LOG: Final[list[str]] = [
    "12-26 10:00:00.000 10321  900  900 I notes   : from an earlier run",
    "12-26 10:00:05.000 10321  900  910 I notes   : opened: 3 notes",
    "12-26 10:00:05.100  1000 1200 1200 I ActivityManager: Displayed com.example.notes",
    "12-26 10:00:05.200 10999  700  700 E other   : FATAL EXCEPTION: main",
    "12-26 10:00:06.000 10321  900  900 E AndroidRuntime: FATAL EXCEPTION: main",
    "12-26 10:00:06.001 10321  900  900 E AndroidRuntime: Process: com.example.notes, PID: 900",
    "12-26 10:00:07.000 10321  955  955 I notes   : started again",
    "12-26 10:00:08.000 system 1200 1300 E ActivityManager: ANR in com.example.notes.debug",
]


def test_the_log_of_one_app(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, log=LOG)
    since: str = "12-26 10:00:05.000"
    messages: list[str] = [line.message for line in phone.logs(since)]
    # Lines from before the crash and after the restart, which have two process numbers.
    assert messages == [
        "opened: 3 notes",
        "FATAL EXCEPTION: main",
        "Process: com.example.notes, PID: 900",
        "started again",
    ]
    assert len(phone.logs()) == 5
    assert [line.time for line in phone.crashes(since)] == ["12-26 10:00:06.000"]
    assert phone.crashes("12-26 10:00:07.000") == ()
    change(stand_in, log=[*LOG, LOG[-1].replace(".debug", " (com.example.notes/.Main)")])
    assert len(phone.crashes(since)) == 2
    assert phone.wait_for_log("again", since).process == 955
    with pytest.raises(PhoneError, match="logged no 'never'"):
        phone.wait_for_log("never", since, wait_seconds=0)


def test_an_unknown_log_is_not_an_empty_one(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, log=["I/notes(900): an older form"])
    with pytest.raises(PhoneError, match="form this package does not know"):
        phone.crashes()


def test_an_empty_log_is_not_a_run_without_a_crash(phone: Phone, stand_in: StandIn) -> None:
    change(stand_in, log=LOG)
    with pytest.raises(PhoneError, match="a crash would not show"):
        phone.crashes("12-27 00:00:00.000")
    assert phone.logs("12-27 00:00:00.000") == ()


def test_the_log_of_an_app_that_is_not_there(phone: Phone, stand_in: StandIn) -> None:
    content: PhoneFile = stand_in.read()
    del content["packages"][APP]
    stand_in.write(content)
    with pytest.raises(PhoneError, match="is not installed"):
        phone.logs()


def test_a_failing_command_says_so(phone: Phone) -> None:
    with pytest.raises(PhoneError, match="ended with 3 on the phone: broken"):
        phone.shell("echo broken >&2; exit 3")


def test_nothing_waits_much_longer_than_asked(phone: Phone, stand_in: StandIn) -> None:
    open_app(stand_in)
    started: float = time.monotonic()
    with pytest.raises(NotOnScreen):
        phone.wait_for(Target("Never"), wait_seconds=0.3)
    assert time.monotonic() - started < 5
