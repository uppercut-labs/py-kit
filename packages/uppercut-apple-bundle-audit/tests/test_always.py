"""What is wrong in any app, without a policy."""

from __future__ import annotations

import plistlib
import shutil
import struct
import subprocess
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Final

import pytest
from uppercut_apple_bundle_audit.cli import main

from .conftest import TEAM, App, binary, signed

RIGHTS: Final[Mapping[str, object]] = {
    "application-identifier": f"{TEAM}.com.example.shop",
    "com.apple.developer.team-identifier": TEAM,
    "get-task-allow": True,
    "keychain-access-groups": [f"{TEAM}.com.example.shop"],
}


def lines(capsys: pytest.CaptureFixture[str], *arguments: str) -> list[str]:
    """The problems that `check` prints, without the last line."""
    code: int = main(["check", *arguments])
    printed: list[str] = capsys.readouterr().out.splitlines()
    assert code == (1 if len(printed) > 1 else 0)
    return printed[:-1]


def test_good_apps_have_no_problem(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(phone.folder)]) == 0
    assert capsys.readouterr().out == "Shop.app: no problems in 4 parts\n"


def test_a_good_mac_app_has_no_problem(mac: App, capsys: pytest.CaptureFixture[str]) -> None:
    assert lines(capsys, str(mac.folder)) == []


def test_every_fault_of_the_build_is_named(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", binary("ios-bad"))
    assert lines(capsys, str(phone.folder)) == [
        ".: loads /opt/homebrew/lib/libleak.dylib, which is only on the Mac that built it",
        ".: looks for libraries in /Users/somebody/build, a folder of the Mac that built it",
        ".: links the private framework SecretKit",
        ".: Info.plist allows iOS 17.0, but the arm64 program needs 18.4",
    ]


def test_an_app_inside_looks_in_its_own_folders(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    clip: str = "AppClips/Clip.app"
    phone.write(f"{clip}/Clip", binary("ios-app"))
    phone.set(f"{clip}/Info.plist", CFBundleExecutable="Clip", CFBundleIdentifier="com.example.shop.Clip", MinimumOSVersion="17.0")
    missing: str = f"{clip}: loads @rpath/ShopKit.framework/ShopKit, which is not in the app"
    assert lines(capsys, str(phone.folder)) == [missing]  # The app around it has the framework, but the clip never looks there.
    phone.write(f"{clip}/Frameworks/ShopKit.framework/ShopKit", binary("ios-kit"))
    phone.write("Shop", binary("ios-kit"))
    shutil.rmtree(phone.folder / "Frameworks")
    assert lines(capsys, str(phone.folder)) == []


def test_a_library_that_was_not_embedded(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.rmtree(phone.folder / "Frameworks")
    assert lines(capsys, str(phone.folder)) == [".: loads @rpath/ShopKit.framework/ShopKit, which is not in the app"]


@pytest.mark.parametrize("text", ["", "  "])
def test_an_empty_purpose_text(phone: App, capsys: pytest.CaptureFixture[str], text: str) -> None:
    phone.set("Info.plist", NSCameraUsageDescription=text)
    assert lines(capsys, str(phone.folder)) == [".: NSCameraUsageDescription has no text"]


def test_a_build_setting_that_was_not_filled_in(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.set("PlugIns/Share.appex/Info.plist", CFBundleIdentifier="$(PRODUCT_BUNDLE_IDENTIFIER).share")
    assert "PlugIns/Share.appex: CFBundleIdentifier still has a build setting in it" in lines(capsys, str(phone.folder))[0]


def test_a_simulator_framework_in_an_app_for_the_phone(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Frameworks/ShopKit.framework/ShopKit", binary("sim-app"))
    assert "Frameworks/ShopKit.framework: is built for iOS simulator, but the app for iOS" in lines(capsys, str(phone.folder))


def test_a_program_that_lacks_one_kind_of_mac(mac: App, capsys: pytest.CaptureFixture[str]) -> None:
    mac.write("Contents/Helpers/shop-tool", binary("mac-tool"))
    assert lines(capsys, str(mac.folder)) == ["Contents/Helpers/shop-tool: has no x86_64, but the app does"]


def test_a_mac_app_may_promise_a_system_older_than_apples_chips(mac: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mac.set("Contents/Info.plist", LSMinimumSystemVersion="10.15")
    assert lines(capsys, str(mac.folder)) == [
        ".: Info.plist allows macOS 10.15, but the x86_64 program needs 13.0",
        ".: Info.plist allows macOS 10.15, but the arm64 program needs 13.0",
    ]
    program: bytes = binary("mac-tool")
    old: bytes = program.replace(b"\x00\x00\x0d\x00\x00\x00\x1a\x00", b"\x00\x00\x0b\x00\x00\x00\x1a\x00")
    assert old != program
    mac.write("Contents/MacOS/Shop", old)
    assert lines(capsys, str(mac.folder)) == []


def test_a_watch_app_may_promise_a_system_older_than_its_64_bit_half(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    ios, watch = (struct.pack("<3I", *numbers) for numbers in ((2, 17 << 16, 26 << 16), (4, 26 << 16, 26 << 16)))
    program: bytes = binary("ios-kit").replace(ios, watch)
    assert program != binary("ios-kit")
    phone.write("Watch/Shop Watch.app/Shop Watch", program)
    assert lines(capsys, str(phone.folder)) == []


def test_an_app_without_a_program_or_a_plist(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", b"#!/bin/sh\n")
    (phone.folder / "PlugIns/Share.appex/Info.plist").unlink()
    assert lines(capsys, str(phone.folder)) == [".: has no program, or it is not a Mach-O file", "PlugIns/Share.appex: has no Info.plist"]


def profile(folder: Path, entitlements: Mapping[str, object], expires: datetime) -> bytes:
    """A profile as Apple writes it: a property list inside a signature."""
    key, certificate, plist, out = (folder / name for name in ("key.pem", "cert.pem", "profile.plist", "profile.der"))
    plist.write_bytes(plistlib.dumps({"Name": "Shop development", "ExpirationDate": expires, "Entitlements": dict(entitlements)}))
    make: list[str] = [
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-subj",
        "/CN=test",
        "-days",
        "2",
        "-keyout",
        str(key),
        "-out",
        str(certificate),
    ]
    subprocess.run(make, check=True, capture_output=True)
    sign: list[str] = ["openssl", "smime", "-sign", "-binary", "-nodetach", "-outform", "der", "-signer", str(certificate), "-inkey", str(key)]
    subprocess.run([*sign, "-in", str(plist), "-out", str(out)], check=True, capture_output=True)
    return out.read_bytes()


GRANTED: Final[Mapping[str, object]] = {**RIGHTS, "application-identifier": f"{TEAM}.*", "keychain-access-groups": [f"{TEAM}.*"]}


def test_a_profile_that_grants_everything(phone: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", signed(binary("ios-app"), RIGHTS))
    phone.write("embedded.mobileprovision", profile(tmp_path, GRANTED, datetime(2099, 1, 1)))
    assert lines(capsys, str(phone.folder)) == []


def test_a_profile_that_ended_or_grants_less(phone: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", signed(binary("ios-app"), {**RIGHTS, "aps-environment": "production"}))
    phone.write("embedded.mobileprovision", profile(tmp_path, {**GRANTED, "application-identifier": f"{TEAM}.com.example.other"}, datetime(2026, 1, 1)))
    assert lines(capsys, str(phone.folder)) == [
        '.: the profile "Shop development" ended on 2026-01-01',
        ".: is signed with another application-identifier than the profile grants",
        ".: is signed with aps-environment, which the profile does not grant",
    ]


def test_a_mac_app_needs_no_profile_for_the_sandbox(mac: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rights: dict[str, object] = {"com.apple.security.app-sandbox": True, "com.apple.security.get-task-allow": True, "keychain-access-groups": [f"{TEAM}.x"]}
    mac.write("Contents/MacOS/Shop", signed(binary("mac-tool"), rights))
    mac.write("Contents/embedded.provisionprofile", profile(tmp_path, {"keychain-access-groups": [f"{TEAM}.*"]}, datetime(2099, 1, 1)))
    assert lines(capsys, str(mac.folder)) == []
    mac.write("Contents/embedded.provisionprofile", profile(tmp_path, {}, datetime(2099, 1, 1)))
    assert lines(capsys, str(mac.folder)) == [".: is signed with keychain-access-groups, which the profile does not grant"]
