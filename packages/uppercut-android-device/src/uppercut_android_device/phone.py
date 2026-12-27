"""One phone and one app on it: install, start, press, look, and give the phone back."""

from __future__ import annotations

import re
import shlex
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from uppercut_android_device.adb import (
    DEFAULT_TIMEOUT_SECONDS,
    LOST,
    Adb,
    Answer,
    choose_device,
    find_adb,
)
from uppercut_android_device.errors import (
    AppNotInFront,
    NotOnScreen,
    PhoneError,
    PhoneInUse,
    PhoneLocked,
    PhoneLost,
    PhoneNotFound,
)
from uppercut_android_device.logs import LogLine, crashes, of_app, parse_log
from uppercut_android_device.png import crop_top, is_whole_png
from uppercut_android_device.screen import PERMISSION_PROMPTS, Box, Node, Screen, Target, parse_screen
from uppercut_android_device.state import STATE_COMMAND, PhoneState, parse_state

INSTALL_TIMEOUT_SECONDS: Final[float] = 600.0
START_WAIT_SECONDS: Final[float] = 15.0
WAKE_WAIT_SECONDS: Final[float] = 5.0
BANNER_WAIT_SECONDS: Final[float] = 20.0
POLL_SECONDS: Final[float] = 0.4
OWNER_POLL_SECONDS: Final[float] = 15.0
SCREEN_ATTEMPTS: Final[int] = 4

PACKAGE_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", re.ASCII)
COMPONENT: Final[re.Pattern[str]] = re.compile(r"^\s*([\w.]+)/([\w.$]+)\s*$", re.MULTILINE)
INSTALL_FAILURE: Final[re.Pattern[str]] = re.compile(r"Failure \[(.*)\]|(INSTALL_\w+.*)")
KEY_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Z0-9_]+")
# Android offers a page of its own settings as a home screen while a phone starts for the first
# time, so it lists its settings app among the home apps.
NOT_A_HOME: Final[frozenset[str]] = frozenset(("com.android.settings", "android"))


@dataclass(frozen=True)
class Before:
    """How the phone was when it was borrowed."""

    was_awake: bool
    was_running: bool


@dataclass(frozen=True)
class Started:
    """A started app. `since` is the phone's clock just before, for `logs`."""

    since: str
    total_ms: int | None


class Phone:
    """One phone, and the one app on it that this object may touch.

    Make it with `connect`. Use `borrow` around the work, so the phone ends as it was.
    """

    def __init__(self, adb: Adb, serial: str, package: str) -> None:
        if PACKAGE_NAME.fullmatch(package) is None:
            raise ValueError(f"{package!r} is not the name of an app")
        self.serial: Final[str] = serial
        self.package: Final[str] = package
        self._adb: Adb = adb
        self._own: frozenset[str] = frozenset((package,))
        self._home: frozenset[str] | None = None

    # Asking the phone, which changes nothing on it

    def adb(self, *arguments: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Answer:
        """Runs one adb command on this phone and no other."""
        answer: Answer = self._adb.run("-s", self.serial, *arguments, timeout=timeout)
        if answer.exit_status != 0 and LOST.search(answer.errors):
            raise PhoneLost(f"{self.serial}: {answer.errors}")
        return answer

    def shell(self, command: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> str:
        """Runs one line in the phone's own shell. Quote what comes from elsewhere."""
        answer: Answer = self.adb("shell", command, timeout=timeout)
        if answer.exit_status != 0:
            said: str = answer.errors or answer.text.strip()
            raise PhoneError(f"`{command}` ended with {answer.exit_status} on the phone: {said}")
        return answer.text.strip()

    def state(self) -> PhoneState:
        """Awake, locked, covered, and what is in front."""
        return parse_state(self.shell(STATE_COMMAND))

    def clock(self) -> str:
        """The phone's own time, in the form that its log uses."""
        return self.shell("date +'%m-%d %H:%M:%S.000'")

    def is_installed(self) -> bool:
        return self._installed_at() != ""

    def _installed_at(self) -> str:
        """Where Android keeps the app's file. It is another place after each install."""
        said: str = self.adb("shell", f"pm path {self.package}").text
        return said.strip() if said.startswith("package:") else ""

    def number(self) -> str:
        """The phone's own serial number, which does not change with its address."""
        return self.shell("getprop ro.serialno")

    def used_by(self) -> str:
        """Which app its owner has open, or nothing. A dark screen or the home screen is free."""
        state: PhoneState = self.state()
        if not state.is_awake or state.is_locked or state.front in ("", *self._home_apps()):
            return ""
        return state.front

    def _home_apps(self) -> frozenset[str]:
        if self._home is None:
            listed: str = self.shell(
                "cmd package query-activities --brief"
                " -a android.intent.action.MAIN -c android.intent.category.HOME"
            )
            names: set[str] = {match[1] for match in COMPONENT.finditer(listed)}
            self._home = frozenset(names - NOT_A_HOME)
        return self._home

    # Borrowing it and giving it back

    @contextmanager
    def borrow(
        self, *, wait_seconds: float = 0.0, allow_locked: bool = False, keep_app: bool = False
    ) -> Iterator[Phone]:
        """The phone for the length of a `with` block. See `begin` and `give_back`."""
        before: Before = self.begin(wait_seconds=wait_seconds, allow_locked=allow_locked)
        try:
            yield self
        finally:
            self.give_back(before, keep_app=keep_app)

    def begin(
        self,
        *,
        wait_seconds: float = 0.0,
        allow_locked: bool = False,
        tell: Callable[[str], None] = lambda reason: None,
    ) -> Before:
        """Waits until its owner puts the phone down, and remembers how it was.

        `tell` hears why it waits. `allow_locked` is for work that needs no screen, such as
        installing and reading logs.
        """
        deadline: float = time.monotonic() + wait_seconds
        while True:
            state: PhoneState = self.state()
            if state.is_locked and not allow_locked:
                raise PhoneLocked(f"{self.serial} is locked. Its owner has to unlock it")
            app: str = self.used_by()
            if not app:
                break
            reason: str = f"{self.serial} is in use: {app} is open"
            left: float = deadline - time.monotonic()
            if left <= 0:
                raise PhoneInUse(reason)
            tell(reason)
            time.sleep(min(OWNER_POLL_SECONDS, left))
        return Before(was_awake=state.is_awake, was_running=self._is_running())

    def give_back(self, before: Before, *, keep_app: bool = False) -> str:
        """Leaves the phone as `before` says, and says in words what was done.

        An app that did not run before is stopped, and one that did goes to the background.
        `keep_app` never stops it: a stopped app gets no push messages until it is opened again.
        A phone whose owner has picked it up meanwhile is left alone.
        """
        state: PhoneState = self.state()
        done: list[str] = []
        is_ours: bool = state.front in self._own | PERMISSION_PROMPTS
        if not before.was_running and not keep_app and self._is_running():
            self.shell(f"am force-stop {self.package}")
            done.append("the app is stopped")
        elif is_ours and not state.is_locked:
            self.shell("input keyevent KEYCODE_HOME")
            done.append("the app is in the background")
        is_free: bool = is_ours or state.front in ("", *self._home_apps())
        if state.is_awake and not before.was_awake:
            if is_free or state.is_locked:
                self.shell("input keyevent KEYCODE_SLEEP")
                done.append("the screen is off")
            else:
                done.append(f"the screen stays on, because {state.front} is open")
        return ", ".join(done) or "nothing had changed"

    def _is_running(self) -> bool:
        return self.adb("shell", f"pidof {self.package}").text.strip() != ""

    # Changing something on it

    def install(self, apk: Path) -> None:
        """Installs or updates the app and keeps its data. It never uninstalls."""
        if not apk.is_file():
            raise PhoneError(f"there is no file {apk}")
        self._require_not_taken()
        old_place: str = self._installed_at()
        file: str = str(apk.absolute())
        answer: Answer = self.adb("install", "-r", file, timeout=INSTALL_TIMEOUT_SECONDS)
        said: str = f"{answer.text}\n{answer.errors}"
        if answer.exit_status == 0 and re.search(r"^Success\b", answer.text, re.MULTILINE):
            if self._installed_at() in ("", old_place):
                raise PhoneError(
                    f"{apk.name} was installed, but it is not {self.package}: another app is on"
                    " the phone now"
                )
            return
        match: re.Match[str] | None = INSTALL_FAILURE.search(said)
        reason: str = said.strip() if match is None else (match[1] or match[2]).strip()
        raise PhoneError(f"{apk.name} was not installed: {reason}{_install_help(reason)}")

    def wake(self) -> None:
        """Turns the screen on. Stops at a lock screen, and turns the screen off again there."""
        state: PhoneState = self.state()
        if state.is_awake:
            self._require_unlocked(state)
            return
        self.shell("input keyevent KEYCODE_WAKEUP")
        state = self._wait_for_state(lambda now: now.is_awake, WAKE_WAIT_SECONDS)
        if state.is_locked:
            self.shell("input keyevent KEYCODE_SLEEP")
        self._require_unlocked(state)

    def launch(
        self, activity: str | None = None, *, link: str | None = None, is_fresh: bool = True
    ) -> Started:
        """Starts the app and waits until it is in front.

        Without `activity` it opens the way its icon does. `link` opens an address that the app
        handles. `is_fresh` stops the app first, so it starts cold.
        """
        arguments: str = self._start_arguments(activity, link)
        self._require_not_taken()
        self.wake()
        since: str = self.clock()
        if is_fresh:
            self.shell(f"am force-stop {self.package}")
        said: str = self.shell(f"am start -W {arguments}")
        # am ends with 0 even when it could not start anything, so only its own word counts.
        if re.search(r"^Status: ok$", said, re.MULTILINE) is None:
            raise PhoneError(f"{self.package} did not start: {_last_lines(said)}")
        self._wait_for_state(
            lambda now: now.front in self._own | PERMISSION_PROMPTS, START_WAIT_SECONDS
        )
        total: re.Match[str] | None = re.search(r"^TotalTime: (\d+)$", said, re.MULTILINE)
        return Started(since, None if total is None else int(total[1]))

    def stop(self) -> None:
        self.shell(f"am force-stop {self.package}")

    def tap(
        self,
        target: Target,
        *,
        wait_seconds: float = 8.0,
        index: int | None = None,
        is_prompt: bool = False,
    ) -> Node:
        """Waits for `target` in the app and presses its middle. Returns what was pressed.

        When several things fit, nothing is pressed unless `index` says which. `is_prompt` looks
        in Android's question about a permission in place of the app.
        """
        packages: frozenset[str] = PERMISSION_PROMPTS if is_prompt else self._own
        node: Node = self.wait_for(
            target, wait_seconds=wait_seconds, index=index, is_prompt=is_prompt
        )
        if not node.is_enabled:
            raise NotOnScreen(f"{target} is on the screen and cannot be pressed now")
        self._require_front(packages)
        x: int
        y: int
        x, y = node.box.centre
        self.shell(f"input tap {x} {y}")
        return node

    def tap_at(self, x: int, y: int) -> None:
        """Presses a point, for a screen that Android cannot describe, such as a game's."""
        self._require_front(self._own)
        self.shell(f"input tap {x} {y}")

    def swipe(self, start: tuple[int, int], end: tuple[int, int], milliseconds: int = 300) -> None:
        self._require_front(self._own)
        self.shell(f"input swipe {start[0]} {start[1]} {end[0]} {end[1]} {milliseconds}")

    def press(self, key: str) -> None:
        """Presses a key by its Android name, such as BACK or ENTER."""
        if KEY_NAME.fullmatch(key) is None:
            raise ValueError(f"{key!r} is not the name of a key")
        self._require_front(self._own)
        self.shell(f"input keyevent KEYCODE_{key.removeprefix('KEYCODE_')}")

    def type_text(self, text: str) -> None:
        """Types into the field that has the cursor. Tap the field first."""
        if not text or not text.isascii() or not text.isprintable() or "%s" in text:
            raise ValueError("Android's input command types only plain ASCII text without '%s'")
        self._require_front(self._own)
        self.shell(f"input text {shlex.quote(text.replace(' ', '%s'))}")

    def scroll_to(self, target: Target, *, max_swipes: int = 8, direction: str = "down") -> Node:
        """Moves the longest list of the app until `target` is inside it."""
        if direction not in ("down", "up"):
            raise ValueError("direction is down or up")
        previous: Screen | None = None
        for _swipe in range(max_swipes + 1):
            screen: Screen = self.screen()
            area: Box = _scrolling_area(screen, self._own)
            found: tuple[Node, ...] = tuple(
                node for node in screen.find(target, self._own) if area.holds(node.box)
            )
            if found:
                return found[0]
            if screen == previous:
                break
            previous = screen
            middle: int = area.centre[0]
            quarter: int = (area.bottom - area.top) // 4
            ends: list[int] = [area.bottom - quarter, area.top + quarter]
            if direction == "up":
                ends.reverse()
            self.swipe((middle, ends[0]), (middle, ends[1]), 500)
            time.sleep(POLL_SECONDS)
        raise NotOnScreen(f"{target} did not come up, which shows {self.screen().shown(self._own)}")

    # Looking at it

    def screen(self) -> Screen:
        """Everything on the screen, with Android's own error message as a failure."""
        said: str = ""
        for attempt in range(SCREEN_ATTEMPTS):
            if attempt:
                time.sleep(POLL_SECONDS * 2)
            # The phone cannot describe a screen that never stops moving, and says so in words.
            said = self.adb("exec-out", "uiautomator dump /dev/tty").text
            if "</hierarchy>" in said:
                screen: Screen = parse_screen(said)
                message: str | None = screen.error_dialog()
                if message is not None:
                    raise AppNotInFront(f"Android shows {message!r} over the app")
                return screen
        raise PhoneError(f"the phone could not describe its screen: {said.strip()[:200]!r}")

    def find(self, target: Target) -> tuple[Node, ...]:
        """Everything in the app that fits `target` now."""
        return self.screen().find(target, self._own)

    def wait_for(
        self,
        target: Target,
        *,
        wait_seconds: float = 8.0,
        index: int | None = None,
        is_prompt: bool = False,
    ) -> Node:
        """The one thing that fits `target`, once it is there."""
        packages: frozenset[str] = PERMISSION_PROMPTS if is_prompt else self._own
        deadline: float = time.monotonic() + wait_seconds
        while True:
            screen: Screen = self.screen()
            if screen.find(target, packages) or time.monotonic() >= deadline:
                return screen.one(target, packages, index)
            time.sleep(POLL_SECONDS)

    def screenshot(self, path: Path, *, crop: int = 0) -> None:
        """Saves what the app shows as a PNG file, without the first `crop` rows of pixels.

        Only while the app is in front, so another app of the owner's is never photographed.
        """
        self._require_front(self._own)
        answer: Answer = self.adb("exec-out", "screencap -p")
        if answer.exit_status != 0 or not is_whole_png(answer.output):
            raise PhoneError(f"the phone gave no whole picture: {answer.errors}")
        self._require_front(self._own)
        path.write_bytes(crop_top(answer.output, crop))

    def logs(self, since: str | None = None) -> tuple[LogLine, ...]:
        """What the app wrote to the log, from `since` on, over every start and crash of it."""
        return of_app(self._log(since), self._user_id())

    def crashes(self, since: str | None = None) -> tuple[LogLine, ...]:
        """Where the app crashed or stopped responding, from `since` on.

        A log without a single line, of any app, is a failure: a crash would not show in it.
        """
        lines: tuple[LogLine, ...] = self._log(since)
        if not lines:
            raise PhoneError("the log holds nothing from that time, so a crash would not show")
        return crashes(lines, self._user_id(), self.package)

    def wait_for_log(self, part: str, since: str, wait_seconds: float = 30.0) -> LogLine:
        """The app's first log line with `part` in it, once it is there."""
        deadline: float = time.monotonic() + wait_seconds
        while True:
            for line in self.logs(since):
                if part in line.message:
                    return line
            if time.monotonic() >= deadline:
                raise PhoneError(f"the app logged no {part!r} within {wait_seconds:.0f} seconds")
            time.sleep(POLL_SECONDS * 2)

    def _log(self, since: str | None) -> tuple[LogLine, ...]:
        # The log is only read. Clearing it would take the owner's other lines away too.
        start: tuple[str, ...] = () if since is None else ("-T", since)
        answer: Answer = self.adb("logcat", "-d", "-v", "threadtime", "-v", "uid", *start)
        if answer.exit_status != 0:
            raise PhoneError(f"the log could not be read: {answer.errors}")
        lines: tuple[LogLine, ...] = parse_log(answer.text)
        rest: list[str] = [
            line for line in answer.text.splitlines() if line and not line.startswith("---------")
        ]
        if rest and not lines:
            raise PhoneError(f"the log is in a form this package does not know: {rest[0]!r}")
        return lines

    def _user_id(self) -> str:
        listed: str = self.shell(f"cmd package list packages -U {self.package}")
        match: re.Match[str] | None = re.search(
            rf"^package:{re.escape(self.package)}\s+uid:(\d+)", listed, re.MULTILINE
        )
        if match is None:
            raise PhoneError(f"{self.package} is not installed on {self.serial}")
        return match[1]

    def _start_arguments(self, activity: str | None, link: str | None) -> str:
        if link is not None:
            return f"-a android.intent.action.VIEW -d {shlex.quote(link)} {self.package}"
        if activity is None:
            return f"-n {shlex.quote(self._launcher())}"
        package: str
        name: str
        package, _slash, name = activity.rpartition("/")
        if package not in ("", self.package):
            raise ValueError(f"{activity} is a part of another app, not of {self.package}")
        return f"-n {shlex.quote(f'{self.package}/{name}')}"

    def _launcher(self) -> str:
        said: str = self.shell(
            "cmd package resolve-activity --brief -a android.intent.action.MAIN"
            f" -c android.intent.category.LAUNCHER {self.package}"
        )
        match: re.Match[str] | None = COMPONENT.search(said)
        if match is None or match[1] != self.package:
            raise PhoneError(f"{self.package} has no icon to open it with, or is not installed")
        return match[0].strip()

    # Guards

    def _require_not_taken(self) -> None:
        """Its owner may have picked the phone up since it was borrowed."""
        app: str = self.used_by()
        if app not in ("", *self._own, *PERMISSION_PROMPTS):
            raise PhoneInUse(f"{self.serial} is in use: {app} is open")

    def _require_unlocked(self, state: PhoneState) -> None:
        if state.is_locked:
            raise PhoneLocked(f"{self.serial} is locked. Its owner has to unlock it")

    def _require_front(self, packages: frozenset[str]) -> None:
        """Nothing is pressed or photographed unless one of `packages` has the screen to itself."""
        deadline: float = time.monotonic() + BANNER_WAIT_SECONDS
        while True:
            state: PhoneState = self.state()
            self._require_unlocked(state)
            if not state.is_awake:
                raise AppNotInFront("the screen is off")
            if state.front not in packages:
                raise AppNotInFront(f"{state.front or 'nothing'} is in front, not {self.package}")
            if not state.is_covered:
                return
            # A notification slides over the app and goes away by itself.
            if time.monotonic() >= deadline:
                raise AppNotInFront("a notification stays over the app")
            time.sleep(POLL_SECONDS)

    def _wait_for_state(
        self, is_reached: Callable[[PhoneState], bool], wait_seconds: float
    ) -> PhoneState:
        deadline: float = time.monotonic() + wait_seconds
        while True:
            state: PhoneState = self.state()
            if is_reached(state):
                return state
            if time.monotonic() >= deadline:
                shown: str = state.front or "nothing"
                light: str = "on" if state.is_awake else "off"
                raise AppNotInFront(f"the screen is {light}, and {shown} is in front")
            time.sleep(POLL_SECONDS)


def connect(
    package: str, *, serial: str | None = None, model: str | None = None, adb: Path | None = None
) -> Phone:
    """The phone that is meant, checked to be that one before anything else is done with it.

    `model` is what the phone calls itself, `ro.product.model`, such as `Pixel 9`. Give it for a
    phone on the network, where another one may get its address.
    """
    client: Adb = Adb(adb or find_adb())
    phone: Phone = Phone(client, choose_device(client, serial), package)
    if serial not in (None, phone.serial):
        # It was found by the name it has on the network, where an old address may linger.
        number: str = phone.number()
        if number != serial:
            raise PhoneNotFound(
                f"the phone at {phone.serial} is {number or 'unknown'}, not {serial}"
            )
    if model is not None:
        found: str = phone.shell("getprop ro.product.model")
        if found != model:
            raise PhoneNotFound(f"{phone.serial} is a {found!r}, not a {model!r}")
    return phone


def _install_help(reason: str) -> str:
    if "UPDATE_INCOMPATIBLE" in reason or "signatures do not match" in reason:
        return (
            ". The app on the phone was signed with another key. Uninstalling it first would"
            " erase its data, so this package does not"
        )
    if "VERSION_DOWNGRADE" in reason:
        return ". The app on the phone is newer"
    return ""


def _last_lines(text: str) -> str:
    return " ".join(text.split("\n")[-3:])


def _scrolling_area(screen: Screen, packages: frozenset[str]) -> Box:
    lists: list[Box] = [
        node.box for node in screen.nodes if node.is_scrollable and node.package in packages
    ]
    return max(lists, key=lambda box: box.bottom - box.top, default=screen.bounds())
