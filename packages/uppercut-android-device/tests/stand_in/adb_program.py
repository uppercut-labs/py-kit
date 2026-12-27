"""A small `adb` for computers without the real one. It runs the same stand-in phones.

ADB_WORLD names a JSON file: the phones, each with a serial, a state, a model and its folder, and
the addresses that `adb connect` reaches and `adb mdns services` announces.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict


class Known(TypedDict):
    serial: str
    state: str
    model: str
    folder: str


class World(TypedDict):
    phones: list[Known]
    reachable: dict[str, Known]
    announced: dict[str, str]


def main(arguments: list[str]) -> int:
    file: Path = Path(os.environ["ADB_WORLD"])
    world: World = json.loads(file.read_text(encoding="utf-8"))
    if arguments[0] == "devices":
        print("List of devices attached")
        for phone in world["phones"]:
            model: str = (
                f" product:x model:{phone['model'].replace('-', '_')} device:x transport_id:1"
            )
            print(
                f"{phone['serial']:22} {phone['state']}{model if phone['state'] == 'device' else ''}"
            )
        return 0
    if arguments[0] == "mdns":
        print("List of discovered mdns services")
        for name, address in world["announced"].items():
            print(f"{name}\t_adb-tls-connect._tcp\t{address}")
        return 0
    if arguments[0] == "connect":
        found: Known | None = world["reachable"].get(arguments[1])
        if found is None:
            print(f"failed to connect to '{arguments[1]}': Connection refused")
            return 0
        world["phones"].append(found)
        file.write_text(json.dumps(world), encoding="utf-8")
        print(f"connected to {arguments[1]}")
        return 0
    assert arguments[0] == "-s"
    return on_phone(world, arguments[1], arguments[2:])


def on_phone(world: World, serial: str, arguments: list[str]) -> int:
    matching: list[Known] = [phone for phone in world["phones"] if phone["serial"] == serial]
    if not matching:
        print(f"adb: device '{serial}' not found", file=sys.stderr)
        return 1
    if matching[0]["state"] != "device":
        print(f"adb: device {matching[0]['state']}", file=sys.stderr)
        return 1
    folder: Path = Path(matching[0]["folder"])
    environment: dict[str, str] = {
        "PATH": f"{folder / 'bin'}:/usr/bin:/bin",
        "STAND_IN_PHONE": str(folder / "phone.json"),
    }
    content: bytes | None = None
    line: str = " ".join(arguments[1:])
    if arguments[0] == "logcat":
        line = " ".join(f"'{word}'" for word in arguments)
    elif arguments[0] == "install":
        content = Path(arguments[-1]).read_bytes()
        line = f"cmd package install {' '.join(arguments[1:-1])} -S {len(content)}"
    if content is None:
        return subprocess.run(["sh", "-c", line], env=environment, check=False).returncode
    return subprocess.run(
        ["sh", "-c", line], env=environment, input=content, check=False
    ).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
