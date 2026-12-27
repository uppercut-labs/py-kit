"""The Android commands this package runs, answering from a file that stands for one phone.

Run as `phone_tools.py NAME ARGUMENTS...` with STAND_IN_PHONE naming the file. The answers have the
form that Android 15 gives. Every command that changes the phone is written down in `calls`.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import zlib
from pathlib import Path
from typing import TypedDict


class Thing(TypedDict, total=False):
    """One thing on a screen of an app. `goes_to` is the screen that pressing it opens."""

    text: str
    description: str
    id: str
    box: list[int]
    package: str
    disabled: bool
    scrollable: bool
    goes_to: str


class Package(TypedDict):
    uid: int
    signer: str
    version: int
    activity: str
    running: bool
    installs: int


class PhoneFile(TypedDict):
    model: str
    number: str
    wakefulness: str
    locked: bool
    locks_when_dark: bool
    behind: str
    front: str
    pop_up: bool
    bubble: str
    shade_reads: int
    home: str
    packages: dict[str, Package]
    screens: dict[str, list[Thing]]
    screen: str
    busy_dumps: int
    start_fails: str
    log: list[str]
    calls: list[str]


def main(name: str, arguments: list[str]) -> int:
    with Path(os.environ["STAND_IN_PHONE"]).open("r+", encoding="utf-8") as file:
        import fcntl  # Not at the top, because Windows has none and imports this file for its types.

        fcntl.flock(file, fcntl.LOCK_EX)
        phone: PhoneFile = json.load(file)
        status: int = run(phone, name, arguments)
        file.seek(0)
        file.truncate()
        json.dump(phone, file)
    return status


def run(phone: PhoneFile, name: str, arguments: list[str]) -> int:
    words: str = " ".join(arguments)
    if name in ("input", "am") or words.startswith("package install"):
        phone["calls"].append(f"{name} {words}")
    if name == "dumpsys":
        return dumpsys(phone, words)
    if name == "getprop":
        print({"ro.product.model": phone["model"], "ro.serialno": phone["number"]}.get(words, ""))
        return 0
    if name == "input":
        return press(phone, arguments)
    if name == "am":
        return activity(phone, arguments)
    if name in ("cmd", "pm"):
        return package(phone, arguments if name == "cmd" else ["package", *arguments])
    if name == "pidof":
        is_running: bool = (
            arguments[0] in phone["packages"] and phone["packages"][arguments[0]]["running"]
        )
        if is_running:
            print("4242")
        return 0 if is_running else 1
    if name == "uiautomator":
        return describe(phone)
    if name == "screencap":
        sys.stdout.buffer.write(picture(phone))
        return 0
    if name == "logcat":
        return logcat(phone, arguments)
    return 127


def dumpsys(phone: PhoneFile, words: str) -> int:
    if words == "power":
        print("POWER MANAGER (dumpsys power)")
        print(f"  mWakefulness={phone['wakefulness']}\n  mWakefulnessChanging=false")
    elif words == "activity activities":
        print("ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)")
        print(f"  mKeyguardShowing={str(phone['locked']).lower()}\n  mAodShowing=false")
    elif words == "window":
        front: str = phone["front"]
        window: str = f"Window{{af12 u0 {front}/{front}.Main}}" if front else "null"
        if phone["bubble"]:
            window = f"Window{{af15 u0 {phone['bubble']}}}"
        if phone["pop_up"]:
            window = "Window{af13 u0 PopupWindow:3b1f}"
        if phone["locked"]:
            window = "Window{af14 u0 NotificationShade}"
        print("WINDOW MANAGER WINDOWS (dumpsys window windows)")
        # A phone with a second display names a focus for each, and the first may be empty.
        print(f"  mCurrentFocus=null\n  mCurrentFocus={window}")
        app: str = f"ActivityRecord{{77 u0 {front}/.Main t12}}" if front else "null"
        print(f"  mFocusedApp={app}")
    elif words == "window windows":
        visible: bool = phone["shade_reads"] > 0 or phone["locked"]
        phone["shade_reads"] = max(0, phone["shade_reads"] - 1)
        print("  Window #1 Window{11 u0 NavigationBar0}:\n    isVisible=true")
        print("  Window #2 Window{12 u0 NotificationShade}:\n    mDisplayId=0")
        print(f"    isOnScreen=true\n    isVisible={str(visible).lower()}")
    return 0


def press(phone: PhoneFile, arguments: list[str]) -> int:
    if arguments[0] == "keyevent":
        key: str = arguments[1].removeprefix("KEYCODE_")
        if key == "WAKEUP":
            phone["wakefulness"] = "Awake"
        elif key == "SLEEP":
            phone["wakefulness"] = "Dozing"
            phone["locked"] = phone["locks_when_dark"]
        elif key == "HOME":
            phone["front"] = phone["home"]
    elif arguments[0] == "tap":
        x, y = int(arguments[1]), int(arguments[2])
        for thing in phone["screens"][phone["screen"]]:
            left, top, right, bottom = thing["box"]
            if left <= x < right and top <= y < bottom and "goes_to" in thing:
                phone["screen"] = thing["goes_to"]
                break
    elif arguments[0] == "swipe":
        distance: int = int(arguments[4]) - int(arguments[2])
        things: list[Thing] = phone["screens"][phone["screen"]]
        lists: list[Thing] = [thing for thing in things if thing.get("scrollable")]
        moving: list[Thing] = [thing for thing in things if thing.get("id") == "row"]
        if lists and moving:
            area: list[int] = lists[0]["box"]
            lowest: int = area[3] - max(thing["box"][3] for thing in moving)
            highest: int = area[1] - min(thing["box"][1] for thing in moving)
            shift: int = min(max(distance, lowest), highest)
            for thing in moving:
                box: list[int] = thing["box"]
                thing["box"] = [box[0], box[1] + shift, box[2], box[3] + shift]
    return 0


def activity(phone: PhoneFile, arguments: list[str]) -> int:
    if arguments[0] == "force-stop":
        stopped: str = arguments[1]
        if stopped in phone["packages"]:
            phone["packages"][stopped]["running"] = False
        if phone["front"] == stopped:
            phone["front"] = phone["behind"]
        return 0
    name: str = arguments[-1].split("/")[0]
    found: Package | None = phone["packages"].get(name)
    print(f"Starting: Intent {{ cmp={arguments[-1]} }}")
    if phone["start_fails"]:
        print(phone["start_fails"])
        return 0
    wanted: str = arguments[arguments.index("-n") + 1] if "-n" in arguments else ""
    if found is None or (wanted and wanted != f"{name}/{found['activity']}"):
        # Android says so in words and still ends with 0.
        print("Error type 3")
        print(f"Error: Activity class {{{wanted}}} does not exist.")
        return 0
    if phone["wakefulness"] == "Awake":
        phone["behind"] = phone["front"]
        phone["front"] = name
    found["running"] = True
    print(
        f"Status: ok\nLaunchState: COLD\nActivity: {wanted}\nTotalTime: 412\nWaitTime: 420\nComplete"
    )
    return 0


def package(phone: PhoneFile, arguments: list[str]) -> int:
    packages: dict[str, Package] = phone["packages"]
    if arguments[1] == "path":
        if arguments[2] not in packages:
            return 1
        # The folder's name is new after each install.
        place: str = f"{arguments[2]}-{packages[arguments[2]]['installs']}"
        print(f"package:/data/app/{place}/base.apk")
    elif arguments[1] == "query-activities":
        print("2 activities found:\n  Activity #0:\n    priority=0 preferredOrder=0 match=0x108000")
        print(f"    {phone['home']}/.Launcher")
        print("  Activity #1:\n    priority=-1000 preferredOrder=0 match=0x108000")
        print("    com.android.settings/.FallbackHome")
    elif arguments[1] == "resolve-activity":
        name: str = arguments[-1]
        if name not in packages:
            print("No activity found")
            return 0
        print("priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false")
        print(f"{name}/{packages[name]['activity']}")
    elif arguments[1] == "list":
        # Android lists every package whose name holds the word.
        for name, found in packages.items():
            if arguments[-1] in name:
                print(f"package:{name} uid:{found['uid']}")
    elif arguments[1] == "install":
        return install(phone, sys.stdin.buffer.read(int(arguments[-1])))
    return 0


def install(phone: PhoneFile, content: bytes) -> int:
    apk: dict[str, str | int] = json.loads(content)
    name: str = str(apk["package"])
    old: Package | None = phone["packages"].get(name)
    if old is not None and old["signer"] != apk["signer"]:
        print(
            "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: Existing package"
            f" {name} signatures do not match newer version; ignoring!]"
        )
        return 1
    if old is not None and old["version"] > int(apk["version"]):
        print("Failure [INSTALL_FAILED_VERSION_DOWNGRADE: Downgrade detected]")
        return 1
    phone["packages"][name] = {
        "uid": old["uid"] if old is not None else 10500,
        "signer": str(apk["signer"]),
        "version": int(apk["version"]),
        "activity": ".Main",
        "running": False,
        "installs": 1 if old is None else old["installs"] + 1,
    }
    print("Success")
    return 0


def quoted(text: str) -> str:
    for plain, written in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")):
        text = text.replace(plain, written)
    return f'"{text}"'


def describe(phone: PhoneFile) -> int:
    if phone["busy_dumps"] > 0:
        phone["busy_dumps"] -= 1
        print("ERROR: could not get idle state.", file=sys.stderr)
        return 0
    lines: list[str] = []
    for thing in phone["screens"][phone["screen"]]:
        left, top, right, bottom = thing["box"]
        lines.append(
            f'<node index="0" text={quoted(thing.get("text", ""))}'
            f' resource-id={quoted(thing.get("id", ""))} class="android.view.View"'
            f" package={quoted(thing.get('package', phone['front']))}"
            f" content-desc={quoted(thing.get('description', ''))}"
            f' clickable="true" enabled="{str(not thing.get("disabled", False)).lower()}"'
            f' scrollable="{str(thing.get("scrollable", False)).lower()}"'
            f' bounds="[{left},{top}][{right},{bottom}]" />'
        )
    print(
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        f'<hierarchy rotation="0">{"".join(lines)}</hierarchy>'
        "UI hierchary dumped to: /dev/tty"
    )
    return 0


def picture(phone: PhoneFile) -> bytes:
    """A small screenshot: red where the status bar is and blue under it."""
    width, height, bar = 40, 80, 10
    rows: bytes = b""
    for index in range(height):
        colour: bytes = b"\xff\x00\x00\xff" if index < bar else b"\x00\x00\xff\xff"
        rows += b"\x00" + colour * width
    parts: list[tuple[bytes, bytes]] = [
        (b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)),
        (b"sRGB", b"\x00"),
        (b"IDAT", zlib.compress(rows)),
        (b"IEND", b""),
    ]
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        for kind, data in parts
    )


def logcat(phone: PhoneFile, arguments: list[str]) -> int:
    since: str = arguments[arguments.index("-T") + 1] if "-T" in arguments else ""
    print("--------- beginning of main")
    for line in phone["log"]:
        if line[:18] >= since:
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
