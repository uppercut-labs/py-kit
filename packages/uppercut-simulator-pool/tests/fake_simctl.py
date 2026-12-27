"""Stands in for `xcrun simctl`. It keeps its simulators in $FAKE_SIMCTL/state.json and every call in calls.txt.

The lists have the fields that Xcode 27 prints. The refusals ("current state: Booted", "already active") are the ones that
scripts in real projects handle. `settings` holds what a call changed, so a test can see what is left behind.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Final, NoReturn, TypedDict

HOME: Final[Path] = Path(os.environ["FAKE_SIMCTL"])


class Device(TypedDict):
    """A simulator. The last three are only for the tests."""

    udid: str
    name: str
    state: str
    deviceTypeIdentifier: str
    runtime: str
    settings: dict[str, str]
    boots: int
    erased: int


class State(TypedDict):
    """The whole pretend Mac. `fail` has the beginnings of calls that fail, `hidden_lists` how often devices are left out."""

    runtimes: list[dict[str, object]]
    devices: list[Device]
    pairs: dict[str, list[str]]
    fail: list[str]
    hidden_lists: int
    boot_seconds: float
    create_seconds: float
    ui_defaults: dict[str, str]


def refuse(message: str, code: int = 149) -> NoReturn:
    sys.stderr.write(f"An error was encountered processing the command (domain=com.apple.CoreSimulator.SimError, code={code}):\n{message}\n")
    sys.exit(code)


def listed(state: State, kind: str) -> dict[str, object]:
    if kind == "runtimes":
        return {"runtimes": state["runtimes"]}
    if kind == "pairs":
        named: dict[str, Device] = {device["udid"]: device for device in state["devices"]}
        pairs: dict[str, object] = {
            key: {"watch": named[watch], "phone": named[phone], "state": "(active, disconnected)"} for key, (watch, phone) in state["pairs"].items()
        }
        return {"pairs": pairs}
    groups: dict[str, list[dict[str, object]]] = {str(runtime["identifier"]): [] for runtime in state["runtimes"]}
    if state["hidden_lists"] > 0:
        state["hidden_lists"] -= 1
        return {"devices": groups}
    for device in state["devices"]:
        shown: dict[str, object] = {"udid": device["udid"], "name": device["name"], "state": device["state"]}
        shown["deviceTypeIdentifier"] = device["deviceTypeIdentifier"]
        shown["isAvailable"] = any(runtime["identifier"] == device["runtime"] and runtime["isAvailable"] for runtime in state["runtimes"])
        groups.setdefault(device["runtime"], []).append(shown)
    return {"devices": groups}


def printed_list(state: State, kind: str) -> str:
    """The list for people, which only tests/mac.sh reads."""
    lines: list[str] = [f"== {kind.capitalize()} =="]
    if kind == "runtimes":
        lines += [f"{item['name']} ({item['version']} - {item['buildversion']}) - {item['identifier']}" for item in state["runtimes"]]
    elif kind == "devices":
        lines += [f"    {device['name']} ({device['udid']}) ({device['state']}) " for device in state["devices"]]
    else:
        lines += [f"{key} (active, disconnected)\n    Watch: ({watch})\n    Phone: ({phone})" for key, (watch, phone) in state["pairs"].items()]
    return "\n".join(lines) + "\n"


def with_device(state: State, words: list[str]) -> str | None:
    action, udid = words[0], words[1]
    device: Device | None = next((item for item in state["devices"] if item["udid"] == udid), None)
    if device is None:
        refuse(f"Invalid device: {udid}")
    on, settings = device["state"] == "Booted", device["settings"]
    if action == "bootstatus":
        device["state"] = "Booted"
        device["boots"] += 1 - on
        time.sleep(state["boot_seconds"])
        return f"Monitoring boot status for {device['name']} ({udid}).\nDevice already booted, nothing to do.\n"
    if action == "shutdown":
        if not on:
            refuse("Unable to shutdown device in current state: Shutdown")
        device["state"] = "Shutdown"
        settings.pop("status_bar", None)
    elif action == "delete":
        state["devices"].remove(device)
    elif action == "erase":
        if on:
            refuse("Unable to erase contents and settings in current state: Booted")
        settings.clear()
        device["erased"] += 1
    elif not on:
        refuse(f"Unable to lookup in current state: {device['state']}")
    elif action == "ui":
        if ".iOS-" not in device["runtime"]:
            refuse("Runtime does not support userInterfaceStyle.")
        if len(words) == 3:
            return settings.get(words[2], state["ui_defaults"][words[2]]) + "\n"
        settings[words[2]] = words[3]
    elif action == "status_bar":
        if words[2] == "clear":
            settings.pop("status_bar", None)
        else:
            settings["status_bar"] = " ".join(words[3:])
    elif action == "privacy":
        if words[2] == "grant":
            settings["privacy"] = f"{settings.get('privacy', '')} {words[4]}:{words[3]}".strip()
        else:
            settings["privacy"] = " ".join(right for right in settings["privacy"].split() if right != f"{words[4]}:{words[3]}")
    elif action == "io":
        Path(words[3]).write_bytes(b"a picture")
    elif action == "install":
        settings["app"] = Path(words[2]).name
    elif action == "spawn":
        key: str = " ".join(words[4:6])
        if words[3] == "read" and key not in settings:
            refuse("The domain/default pair does not exist", 1)
        if words[3] == "read":
            return f"{settings[key]}\n"
        if words[3] == "write":
            settings[key] = words[7]
        else:
            del settings[key]
    return None


def main(words: list[str]) -> None:
    with (HOME / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state: State = json.loads((HOME / "state.json").read_text(encoding="utf-8"))
        with (HOME / "calls.txt").open("a", encoding="utf-8") as calls:
            calls.write(" ".join(words) + "\n")
        printed: str | None = None
        if " ".join(words).startswith(tuple(state["fail"])):
            refuse("Injected failure")
        if words[0] == "list":
            printed = json.dumps(listed(state, words[1])) if words[2:] == ["-j"] else printed_list(state, words[1])
        elif words[0] == "create":
            udid: str = str(uuid.uuid4()).upper()
            state["devices"].append(
                {
                    "udid": udid,
                    "name": words[1],
                    "state": "Shutdown",
                    "deviceTypeIdentifier": words[2],
                    "runtime": words[3],
                    "settings": {},
                    "boots": 0,
                    "erased": 0,
                }
            )
            time.sleep(state["create_seconds"])
            printed = udid + "\n"
        elif words[0] == "pair":
            key: str = str(uuid.uuid4()).upper()
            state["pairs"][key] = [words[1], words[2]]
            printed = key + "\n"
        elif words[0] == "pair_activate":
            refuse("This pair is already active")
        else:
            printed = with_device(state, words)
        # The tests read it at any moment, so it is never half written.
        part: Path = HOME / "state.json.part"
        part.write_text(json.dumps(state), encoding="utf-8")
        part.replace(HOME / "state.json")
    sys.stdout.write(printed or "")


if __name__ == "__main__":
    main(sys.argv[2:])
