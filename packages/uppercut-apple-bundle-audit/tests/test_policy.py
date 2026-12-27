"""What a project's policy says about its app."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import pytest
from uppercut_apple_bundle_audit.cli import main

from .conftest import PRIVACY, App, binary, signed
from .test_always import lines

MANIFEST: Final[Mapping[str, object]] = {
    "apis": {"UserDefaults": ["CA92.1"], "FileTimestamp": ["3B52.1", "C617.1"]},
    "collected": {"DeviceID": {"linked": True, "tracking": False, "purposes": ["AppFunctionality"]}},
}


@pytest.mark.parametrize("name", ["phone", "mac"])
def test_the_policy_written_from_an_app_passes_it(name: str, request: pytest.FixtureRequest, capsys: pytest.CaptureFixture[str]) -> None:
    app: App = request.getfixturevalue(name)
    assert main(["policy", str(app.folder)]) == 0
    file: Path = app.folder.parent / "made.json"
    file.write_text(capsys.readouterr().out, encoding="utf-8")
    assert lines(capsys, str(app.folder), "--policy", str(file)) == []
    app.write("PlugIns/New.appex/New", b"")
    assert "PlugIns/New.appex: is in the app, but not in the policy's contents" in lines(capsys, str(app.folder), "--policy", str(file))


@pytest.mark.parametrize(
    ("rules", "problem"),
    [
        ({"info": {"NSBonjourServices": ["_shop._tcp"]}}, "NSBonjourServices is None, not ['_shop._tcp']"),
        ({"infoPresent": ["UILaunchScreen", "UIApplicationSceneManifest"]}, "Info.plist has no UIApplicationSceneManifest"),
        ({"infoAbsent": ["UILaunchScreen"]}, "Info.plist has UILaunchScreen, which it should not"),
        ({"purposes": ["NSCameraUsageDescription", "NSMicrophoneUsageDescription"]}, "has no purpose text NSMicrophoneUsageDescription"),
        ({"purposes": []}, "has the purpose text NSCameraUsageDescription, which the policy does not name"),
        ({"architectures": ["arm64", "arm64e"]}, "is built for arm64, not arm64, arm64e"),
        ({"minimumOS": "18"}, "needs 17.0, not 18"),
        ({"frameworks": ["UIKit"]}, "links AVFoundation, which the policy does not allow"),
        ({"forbiddenFrameworks": ["AVFoundation"]}, "links AVFoundation, which the policy forbids"),
        ({"signature": "team"}, "its signature is none, not team"),
        ({"hardenedRuntime": True}, "is signed without the hardened runtime, which notarizing needs"),
        ({"icon": True}, "Info.plist names no icon"),
        ({"entitlements": {"aps-environment": None}}, "has no entitlement aps-environment"),
        ({"privacy": {**MANIFEST, "tracking": True}}, "the privacy manifest says tracking is False"),
        ({"privacy": {**MANIFEST, "domains": ["ads.example.com"]}}, "the privacy manifest names other tracking domains"),
        ({"privacy": {**MANIFEST, "apis": {"UserDefaults": ["CA92.1"]}}}, "has the reason for using FileTimestamp, which the policy does not name"),
        (
            {"privacy": {**MANIFEST, "apis": {"UserDefaults": ["1C8F.1"], "FileTimestamp": ["3B52.1", "C617.1"]}}},
            "the reasons for using UserDefaults are ['CA92.1'], not ['1C8F.1']",
        ),
        ({"privacy": {**MANIFEST, "collected": {}}}, "has the collected data DeviceID, which the policy does not name"),
        ({"privacy": {**MANIFEST, "collected": {"DeviceID": {"linked": False}}}}, "collected data DeviceID: linked is True, not False"),
    ],
)
def test_each_rule_can_fail(phone: App, capsys: pytest.CaptureFixture[str], rules: Mapping[str, object], problem: str) -> None:
    assert lines(capsys, str(phone.folder), "--policy", str(phone.policy(rules=rules))) == [f".: {problem}"]


def test_the_same_rules_can_pass(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", signed(binary("ios-app"), {"aps-environment": "production"}, flags=0x10000))
    phone.write("Icon60x60@2x.png", b"png")
    phone.set("Info.plist", CFBundleIcons={"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["Icon60x60"]}})
    rules: dict[str, object] = {
        "info": {"CFBundleIdentifier": "com.example.shop"},
        "infoPresent": ["UILaunchScreen"],
        "infoAbsent": ["UIFileSharingEnabled"],
        "purposes": ["NSCameraUsageDescription"],
        "architectures": ["arm64"],
        "minimumOS": "17",
        "frameworks": ["AVFoundation", "UIKit"],
        "forbiddenFrameworks": ["WebKit"],
        "signature": "team",
        "hardenedRuntime": True,
        "icon": True,
        "entitlements": {"aps-environment": "production"},
        "privacy": MANIFEST,
    }
    assert lines(capsys, str(phone.folder), "--policy", str(phone.policy(rules=rules))) == []


def test_no_manifest_at_all(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    (phone.folder / "PrivacyInfo.xcprivacy").unlink()
    assert lines(capsys, str(phone.folder), "--policy", str(phone.policy(rules={"privacy": {}}))) == [".: has no PrivacyInfo.xcprivacy"]


def test_a_reason_that_is_declared_twice(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    entries: object = PRIVACY["NSPrivacyAccessedAPITypes"]
    assert isinstance(entries, list)
    phone.set("PrivacyInfo.xcprivacy", NSPrivacyAccessedAPITypes=[*entries, entries[0]])
    found: list[str] = lines(capsys, str(phone.folder), "--policy", str(phone.policy(rules={"privacy": MANIFEST})))
    assert found == [".: the privacy manifest declares UserDefaults twice"]


def test_a_mac_app_and_the_program_in_it_have_their_own_rights(mac: App, capsys: pytest.CaptureFixture[str]) -> None:
    mac.write("Contents/Helpers/shop-tool", binary("mac-app"))
    sandbox: str = "com.apple.security.app-sandbox"
    policy: Path = mac.folder.parent / "policy.json"
    policy.write_text(json.dumps({"items": {".": {"entitlements": {sandbox: True}}, "Contents/Helpers/shop-tool": {"entitlements": {}}}}), encoding="utf-8")
    assert lines(capsys, str(mac.folder), "--policy", str(policy)) == [
        f"Contents/Helpers/shop-tool: has the entitlement {sandbox}, which the policy does not name"
    ]
    assert lines(capsys, str(mac.folder), "--policy", str(mac.policy(rules={"entitlements": {sandbox: False}}))) == [
        f".: the entitlement {sandbox} is True, not False"
    ]


def test_a_simulator_build_shows_the_entitlements_from_its_section(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", binary("sim-app"))
    rules: dict[str, object] = {"entitlements": {"com.apple.developer.associated-domains": ["applinks:example.com"]}}
    assert not [line for line in lines(capsys, str(phone.folder), "--policy", str(phone.policy(rules=rules))) if "entitlement" in line]


def test_a_release_may_not_be_debugged_or_be_for_the_simulator(mac: App, capsys: pytest.CaptureFixture[str]) -> None:
    assert lines(capsys, str(mac.folder), "--policy", str(mac.policy(release=True))) == [".: may be debugged (get-task-allow), so it is no release build"]


def test_a_release_for_the_simulator(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", binary("sim-app"))
    assert ".: is built for the simulator, so it is no release build" in lines(capsys, str(phone.folder), "--policy", str(phone.policy(release=True)))


def test_files_and_text(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Settings/.env.local", b"A=1")
    phone.write("big.bin", b"\0" * ((1 << 22) - 9) + b"/Users/somebody/x" + b"\0" * 50)
    policy: Path = phone.policy(forbiddenFiles=[".env*", "*.map"], requiredFiles=["licenses.txt", "Info.plist"], forbiddenText=["/Users/[a-z]+/"])
    assert lines(capsys, str(phone.folder), "--policy", str(policy)) == [
        "Settings/.env.local: is a file that may not be in the app",
        "licenses.txt: no such file is in the app",
        "big.bin: has text that may not be in the app (forbiddenText 1)",
    ]


def test_a_framework_that_needs_a_purpose_text(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    needs: dict[str, list[str]] = {"AVFoundation": ["NSCameraUsageDescription", "NSMicrophoneUsageDescription"], "HealthKit": ["NSHealthShareUsageDescription"]}
    found: list[str] = lines(capsys, str(phone.folder), "--policy", str(phone.policy(purposesByFramework=needs)))
    assert found == [".: links a framework that needs NSMicrophoneUsageDescription, which Info.plist lacks"]


def test_rules_for_a_part_that_is_gone(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    found: list[str] = lines(capsys, str(phone.folder), "--policy", str(phone.policy("PlugIns/Widget*.appex", {})))
    assert found == ["PlugIns/Widget*.appex: the policy has rules for this, but the app has no such part"]


def test_a_part_that_is_missing_from_the_contents(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    listed: list[str] = ["Frameworks/*.framework", "PlugIns/Share.appex", "Watch/*.app", "PlugIns/Widget.appex"]
    found: list[str] = lines(capsys, str(phone.folder), "--policy", str(phone.policy(contents=listed)))
    assert found == ["PlugIns/Widget.appex: is in the policy's contents, but not in the app"]


def cut(app: App) -> None:
    file: Path = app.folder / "Contents/Resources/Shop.icns"
    file.write_bytes(file.read_bytes()[:-2])


def small(app: App) -> None:
    file: Path = app.folder / "Contents/Resources/Shop.icns"
    file.write_bytes(file.read_bytes().replace(b"ic10", b"ic07"))


def gone(app: App) -> None:
    (app.folder / "Contents/Resources/Shop.icns").unlink()


def in_catalog(app: App) -> None:
    app.set("Contents/Info.plist", CFBundleIconFile=None, CFBundleIconName="AppIcon")


@pytest.mark.parametrize(
    ("fault", "problem"),
    [
        (cut, "Shop.icns is not a whole icon file"),
        (small, "Shop.icns has no picture of 512 pixels or more"),
        (gone, "the icon Shop.icns is not in the app"),
        (in_catalog, 'the icon "AppIcon" is in no asset catalog: there is no Assets.car'),
    ],
)
def test_icons(mac: App, capsys: pytest.CaptureFixture[str], fault: Callable[[App], None], problem: str) -> None:
    policy: str = str(mac.policy(rules={"icon": True}))
    assert lines(capsys, str(mac.folder), "--policy", policy) == []
    fault(mac)
    assert lines(capsys, str(mac.folder), "--policy", policy) == [f".: {problem}"]


@pytest.mark.parametrize(
    "document",
    [
        "[]",
        "{",
        '{"itmes": {}}',
        '{"items": {".": {"architecture": ["arm64"]}}}',
        '{"items": {".": {"signature": "apple"}}}',
        '{"items": {".": {"icon": "yes"}}}',
        '{"items": {".": {"privacy": {"api": {}}}}}',
        '{"forbiddenText": ["("]}',
        '{"contents": "Frameworks"}',
    ],
)
def test_a_wrong_policy_is_exit_2(phone: App, document: str) -> None:
    file: Path = phone.folder.parent / "policy.json"
    file.write_text(document, encoding="utf-8")
    assert main(["check", str(phone.folder), "--policy", str(file)]) == 2


def test_a_private_framework_is_reported_once(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    phone.write("Shop", binary("ios-bad"))
    main(["policy", str(phone.folder)])
    policy: Path = phone.folder.parent / "written.json"
    policy.write_text(capsys.readouterr().out, encoding="utf-8")
    main(["check", str(phone.folder), "--policy", str(policy)])
    said: list[str] = [line for line in capsys.readouterr().out.splitlines() if "SecretKit" in line]
    assert said == [".: links the private framework SecretKit"]


@pytest.mark.parametrize(("number", "name"), [(0, "arm64"), (2, "arm64e"), (12, "arm64e.x1"), (19, "arm64 of type 19")])
def test_newer_kinds_of_arm64_are_not_taken_for_plain_arm64(phone: App, capsys: pytest.CaptureFixture[str], number: int, name: str) -> None:
    program: bytearray = bytearray(binary("ios-app"))
    program[8:12] = (0x80000000 | number).to_bytes(4, "little")
    phone.write("Shop", bytes(program))
    main(["inspect", str(phone.folder)])
    assert json.loads(capsys.readouterr().out)[0]["programs"][0]["architecture"] == name
