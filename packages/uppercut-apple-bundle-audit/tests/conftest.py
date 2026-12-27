"""Builds small apps from real Mach-O files, so that every test can break one thing in them."""

from __future__ import annotations

import gzip
import json
import plistlib
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

BINARIES: Final[Path] = Path(__file__).parent / "binaries"
TEAM: Final[str] = "ABCDE12345"
PRIVACY: Final[Mapping[str, object]] = {
    "NSPrivacyTracking": False,
    "NSPrivacyTrackingDomains": [],
    "NSPrivacyAccessedAPITypes": [
        {"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults", "NSPrivacyAccessedAPITypeReasons": ["CA92.1"]},
        {"NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryFileTimestamp", "NSPrivacyAccessedAPITypeReasons": ["C617.1", "3B52.1"]},
    ],
    "NSPrivacyCollectedDataTypes": [
        {
            "NSPrivacyCollectedDataType": "NSPrivacyCollectedDataTypeDeviceID",
            "NSPrivacyCollectedDataTypeLinked": True,
            "NSPrivacyCollectedDataTypeTracking": False,
            "NSPrivacyCollectedDataTypePurposes": ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
        }
    ],
}


def binary(name: str) -> bytes:
    """One of the files that binaries/build.sh made."""
    return gzip.decompress((BINARIES / f"{name}.gz").read_bytes())


def signed(program: bytes, entitlements: Mapping[str, object], team: str | None = TEAM, flags: int = 0) -> bytes:
    """Adds a signature in the form Xcode writes: a list of blobs at the end, and a load command that points to it."""
    identifier: bytes = b"com.example.shop\0"
    owner: bytes = (team or "").encode() + b"\0"
    fixed: int = 52
    directory: bytes = struct.pack(
        ">9I4BI3I", 0xFADE0C02, fixed + len(identifier) + len(owner), 0x20200, flags, fixed, fixed, 0, 0, 0, 32, 2, 0, 12, 0, 0, fixed + len(identifier), 0
    )
    directory = directory[:48] + struct.pack(">I", fixed + len(identifier) if team else 0) + identifier + owner
    rights: bytes = b"  " + plistlib.dumps(dict(entitlements))  # Real files have been seen with spaces in front.
    blobs: list[tuple[int, bytes]] = [
        (0, directory[:4] + struct.pack(">I", len(directory)) + directory[8:]),
        (5, struct.pack(">2I", 0xFADE7171, 8 + len(rights)) + rights),
        (0x10000, struct.pack(">2I", 0xFADE0B01, 8 + (32 if team else 0)) + b"c" * (32 if team else 0)),
    ]
    index, body, at = b"", b"", 12 + 8 * len(blobs)
    for slot, blob in blobs:
        index += struct.pack(">2I", slot, at + len(body))
        body += blob
    signature: bytes = struct.pack(">3I", 0xFADE0CC0, at + len(body), len(blobs)) + index + body
    count, size = struct.unpack_from("<2I", program, 16)
    command: bytes = struct.pack("<4I", 0x1D, 16, len(program), len(signature))
    end: int = 32 + size
    assert program[end : end + 16] == b"\0" * 16, "no room for another load command"
    return program[:16] + struct.pack("<2I", count + 1, size + 16) + program[24:end] + command + program[end + 16 :] + signature


@dataclass(frozen=True)
class App:
    """An app on disk."""

    folder: Path

    def write(self, name: str, data: bytes) -> None:
        """Puts a file into it."""
        (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_bytes(data)

    def set(self, name: str, **changes: object) -> None:
        """Changes keys of a property list. None takes a key out."""
        file: Path = self.folder / name
        values: dict[str, object] = {**(plistlib.loads(file.read_bytes()) if file.exists() else {}), **changes}
        self.write(name, plistlib.dumps({key: value for key, value in values.items() if value is not None}, fmt=plistlib.FMT_BINARY))

    def policy(self, item: str = ".", rules: Mapping[str, object] | None = None, **whole: object) -> Path:
        """Writes a policy next to the app."""
        file: Path = self.folder.parent / "policy.json"
        file.write_text(json.dumps({**whole, **({"items": {item: rules}} if rules is not None else {})}), encoding="utf-8")
        return file


@pytest.fixture
def phone(tmp_path: Path) -> App:
    """An iPhone app with a framework, an extension and a watch app, and nothing wrong."""
    app: App = App(tmp_path / "Shop.app")
    app.write("Shop", binary("ios-app"))
    names: dict[str, object] = {
        "CFBundleExecutable": "Shop",
        "CFBundleIdentifier": "com.example.shop",
        "CFBundleShortVersionString": "1.2",
        "CFBundleVersion": "7",
    }
    app.set("Info.plist", **names, MinimumOSVersion="17.0", NSCameraUsageDescription="To scan a code.", UILaunchScreen={})
    app.set("PrivacyInfo.xcprivacy", **PRIVACY)
    app.write("Frameworks/ShopKit.framework/ShopKit", binary("ios-kit"))
    app.set("Frameworks/ShopKit.framework/Info.plist", CFBundleExecutable="ShopKit", CFBundleIdentifier="com.example.shop.kit", MinimumOSVersion="17.0")
    app.write("PlugIns/Share.appex/Share", binary("ios-kit"))
    app.set("PlugIns/Share.appex/Info.plist", CFBundleExecutable="Share", CFBundleIdentifier="com.example.shop.share", MinimumOSVersion="17.0")
    app.write("Watch/Shop Watch.app/Shop Watch", binary("watch-app"))
    app.set("Watch/Shop Watch.app/Info.plist", CFBundleExecutable="Shop Watch", CFBundleIdentifier="com.example.shop.watch", MinimumOSVersion="10.0")
    return app


@pytest.fixture
def mac(tmp_path: Path) -> App:
    """A sandboxed Mac app for both kinds of Mac."""
    app: App = App(tmp_path / "Shop.app")
    app.write("Contents/MacOS/Shop", binary("mac-app"))
    app.set("Contents/Info.plist", CFBundleExecutable="Shop", CFBundleIdentifier="com.example.shop", LSMinimumSystemVersion="13.0", CFBundleIconFile="Shop")
    app.write("Contents/Resources/Shop.icns", b"icns" + struct.pack(">I", 24) + b"ic10" + struct.pack(">I", 16) + b"\x89PNG\r\n\x1a\n")
    return app
