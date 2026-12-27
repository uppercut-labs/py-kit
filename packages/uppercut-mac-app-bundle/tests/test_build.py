"""Building an app through the command, from real Mach-O files."""

from __future__ import annotations

import json
import plistlib
import shutil
from pathlib import Path
from typing import Final

import pytest
from PIL import Image
from uppercut_mac_app_bundle.bundle import signing_order

from .conftest import Built, Command, Mac, Outcome, build_arguments
from .machos import link, links_seen_by_otool

INSIDE: Final[str] = "@executable_path/../Frameworks"


def info(app: Path) -> dict[str, object]:
    found: dict[str, object] = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    return found


def files(app: Path) -> set[str]:
    contents: Path = app / "Contents"
    return {str(path.relative_to(contents)) for path in contents.rglob("*") if path.is_file()}


def test_a_whole_app(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    notes: Path = tmp_path / "notes"
    notes.mkdir()
    (notes / "a.txt").write_text("one", encoding="utf-8")
    done: Outcome = run(
        *build_arguments(built, tmp_path / "out", "--binary", f"{built.helper}=play", "--icon", built.icon),
        *("--resource", notes, "--resource", f"{notes / 'a.txt'}=docs/first.txt"),
        *("--info", "NSPrincipalClass=NSApplication", "--info", "LSUIElement=true", "--info", "Answer=42"),
    )
    assert (done.status, done.out) == (0, f"{tmp_path / 'out' / 'Player.app'}\n"), done.err
    app: Path = tmp_path / "out" / "Player.app"
    assert files(app) == {
        "Info.plist",
        "MacOS/player",
        "MacOS/play",
        "Frameworks/libband.dylib",
        "Frameworks/libtone.1.dylib",
        "Resources/AppIcon.icns",
        "Resources/notes/a.txt",
        "Resources/docs/first.txt",
        "_CodeSignature/CodeResources",
    }
    assert info(app) == {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Player",
        "CFBundleExecutable": "player",
        "CFBundleIconFile": "AppIcon",
        "CFBundleIdentifier": "com.example.player",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Player",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.2.0",
        "CFBundleVersion": "1.2.0",
        "LSMinimumSystemVersion": "14.2",  # the program needs 13.0, but one of its libraries needs this
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "LSUIElement": True,
        "Answer": 42,
    }
    assert [path.name for path in (tmp_path / "out").iterdir()] == ["Player.app"]


def test_the_libraries_are_found_inside_the_app(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    done: Outcome = run(*build_arguments(built, tmp_path, "--json"))
    record: dict[str, object] = json.loads(done.out)
    assert record["libraries"] == [
        {"name": "libband.dylib", "source": str(built.wave.resolve())},
        {"name": "libtone.1.dylib", "source": str(built.tone.resolve())},
    ]
    assert (record["minimumMacos"], record["architectures"], record["signedWith"]) == ("14.2", ["arm64"], "-")
    contents: Path = tmp_path / "Player.app" / "Contents"
    assert links_seen_by_otool(contents / "MacOS" / "player")[0] == f"{INSIDE}/libband.dylib"
    assert links_seen_by_otool(contents / "Frameworks" / "libband.dylib")[:2] == [
        f"{INSIDE}/libband.dylib",
        f"{INSIDE}/libtone.1.dylib",
    ]
    assert str(built.wave.parent).encode() not in (contents / "MacOS" / "player").read_bytes()


def test_signs_what_is_needed_first(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    rights: Path = tmp_path / "app.entitlements"
    rights.write_bytes(plistlib.dumps({"com.apple.security.device.audio-input": True}))
    script: Path = tmp_path / "update"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    identity: str = "Developer ID Application: Example (TEAM)"
    more: list[str | Path] = ["--binary", built.helper, "--binary", script]
    done: Outcome = run(
        *build_arguments(built, tmp_path / "out", *more, "--entitlements", rights, "--identity", identity)
    )
    assert done.status == 0, done.err
    signed: list[str] = mac.signed()
    assert signed.index("libtone.1.dylib") < signed.index("libband.dylib")
    assert sorted(signed) == ["Player.app", "libband.dylib", "libtone.1.dylib", "player-cli", "update"]
    assert signed[-1] == "Player.app"
    by_name: dict[str, list[str]] = {Path(call[-1]).name: call for call in mac.calls("codesign") if "--sign" in call}
    assert [name for name, call in by_name.items() if "--entitlements" in call] == ["Player.app"]
    assert sorted(name for name, call in by_name.items() if "runtime" in call) == ["Player.app", "player-cli"]
    assert all("--timestamp" in call and identity in call for call in by_name.values())
    assert "com.example.player.player-cli" in by_name["player-cli"]


def test_ad_hoc_is_the_default_and_not_hardened(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path))
    calls: list[list[str]] = [call for call in mac.calls("codesign") if "--sign" in call]
    assert calls and all(call[1:4] == ["--sign", "-", "--timestamp=none"] and "runtime" not in call for call in calls)
    assert mac.calls("xattr") != []


def test_an_app_that_starts_with_a_script(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    launcher: Path = tmp_path / "launch.sh"
    launcher.write_text('#!/bin/sh\nexec "$(dirname "$0")/player"\n', encoding="utf-8")
    words: list[str | Path] = ["build", "--name", "Two Words", "--id", "com.example.two", "--version", "1.0.0"]
    done: Outcome = run(
        *words, "--binary", f"{launcher}=Two Words", "--binary", built.helper, "--out", tmp_path, "--json"
    )
    assert done.status == 0, done.err
    app: Path = tmp_path / "Two Words.app"
    assert info(app)["CFBundleExecutable"] == "Two Words"
    assert info(app)["LSMinimumSystemVersion"] == "13.0"
    assert json.loads(done.out)["architectures"] == ["arm64"]


def test_a_rebuild_leaves_nothing_of_the_last_one(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    old: Path = tmp_path / "old.txt"
    old.write_text("old", encoding="utf-8")
    run(*build_arguments(built, tmp_path / "out", "--resource", old))
    assert run(*build_arguments(built, tmp_path / "out")).status == 0
    assert "Resources/old.txt" not in files(tmp_path / "out" / "Player.app")


def test_a_failed_build_leaves_the_last_app(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path))
    before: set[str] = files(tmp_path / "Player.app")
    mac.switch("locked-keychain")
    failed: Outcome = run(*build_arguments(built, tmp_path, "--version", "2.0.0"))
    assert failed.status == 1
    assert "The login keychain is locked in this session, as it is over ssh" in failed.err
    assert files(tmp_path / "Player.app") == before
    assert info(tmp_path / "Player.app")["CFBundleVersion"] == "1.2.0"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Player.app", "stand-in"]


def test_another_app_is_not_replaced(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path))
    refused: Outcome = run(*build_arguments(built, tmp_path, "--id", "com.example.other"))
    assert refused.status == 1
    assert "is com.example.player, not com.example.other. It was left alone" in refused.err
    (tmp_path / "out" / "Player.app").mkdir(parents=True)
    assert "is not an app. It was left alone" in run(*build_arguments(built, tmp_path / "out")).err


def test_a_version_for_people_and_one_for_macos(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path, "--version", "2.0.0-beta.1", "--build-number", "57"))
    found: dict[str, object] = info(tmp_path / "Player.app")
    assert (found["CFBundleShortVersionString"], found["CFBundleVersion"]) == ("2.0.0", "57")


def test_the_icon_holds_every_size(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path, "--icon", built.icon))
    icon: Path = tmp_path / "Player.app" / "Contents" / "Resources" / "AppIcon.icns"
    with Image.open(icon) as image:
        assert image.format == "ICNS"
        assert set(image.info["sizes"]) == {
            (16, 16, 2), (32, 32, 2), (128, 128, 1), (128, 128, 2), (256, 256, 1), (256, 256, 2), (512, 512, 1), (512, 512, 2),
        }  # fmt: skip
        image.load()
        assert image.size == (1024, 1024)
    data: bytes = icon.read_bytes()
    assert b"icp4" not in data and b"icp5" not in data
    assert b"ic04" in data and b"ic05" in data
    again: Outcome = run(*build_arguments(built, tmp_path / "again", "--icon", icon))
    assert again.status == 0
    assert (tmp_path / "again" / "Player.app" / "Contents" / "Resources" / "AppIcon.icns").read_bytes() == data


def test_an_unsigned_app_can_be_built_anywhere(
    run: Command, built: Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    words: list[str | Path] = ["build", "--name", "Plain", "--id", "com.example.plain", "--version", "1.0", "--binary"]
    assert run(*words, built.helper, "--out", tmp_path / "out", "--no-sign").status == 0
    signed: Outcome = run(*words, built.helper, "--out", tmp_path / "out")
    assert signed.status == 1
    assert "there is no xattr here. This step needs a Mac with Apple's Command Line Tools" in signed.err


@pytest.mark.parametrize(
    ("more", "text"),
    [
        (["--min-macos", "13.0"], "libtone.1.dylib needs macOS 14.2, but the app says 13.0"),
        (["--info", "CFBundleVersion=9"], "CFBundleVersion has an option of its own"),
        (["--info", "nothing"], "--info needs KEY=value"),
        (["--id", "player"], "is not a bundle ID"),
        (["--version", "v1"], "is not a version"),
        (["--build-number", "1a"], "is not a build number"),
        (["--name", "a/b"], "cannot be the name of an app"),
        (["--resource", "/no/such/file"], "there is no /no/such/file"),
        (["--resource", "/etc/passwd=../../passwd"], "is not a path inside the app"),
        (["--binary", "/no/such/program"], "there is no program /no/such/program"),
        (["--icon", "/etc/passwd"], "neither a PNG image nor an .icns file"),
        (["--info-file", "/etc/passwd"], "is not a property list"),
    ],
)
def test_what_is_wrong_is_said(
    run: Command, mac: Mac, built: Built, tmp_path: Path, more: list[str], text: str
) -> None:
    done: Outcome = run(*build_arguments(built, tmp_path / "out", *more))
    assert (done.status, done.out) == (1, "")
    assert text in done.err
    assert list((tmp_path / "out").glob("*")) == []


def test_a_small_icon_is_not_enlarged(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    Image.new("RGB", (512, 512)).save(tmp_path / "small.png")
    assert "is 512 by 512" in run(*build_arguments(built, tmp_path, "--icon", tmp_path / "small.png")).err


def test_a_library_outside_the_app_is_found_out(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    words: list[str | Path] = ["build", "--name", "Player", "--id", "com.example.player", "--version", "1.0.0"]
    done: Outcome = run(*words, "--binary", built.program, "--out", tmp_path)
    assert f"links {built.wave}, which is not in the app" in done.err


def test_a_resource_bundle_without_code_is_not_signed(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    """Swift packages make such bundles, without an Info.plist, which codesign refuses."""
    bundle: Path = tmp_path / "Player_Player.bundle"
    bundle.mkdir()
    (bundle / "words.json").write_text("{}", encoding="utf-8")
    done: Outcome = run(*build_arguments(built, tmp_path / "out", "--resource", bundle))
    assert done.status == 0, done.err
    assert bundle.name not in mac.signed()
    assert "Resources/Player_Player.bundle/words.json" in files(tmp_path / "out" / "Player.app")


def test_the_same_in_an_app_inside_the_app(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    bundle: Path = tmp_path / "Player_Player.bundle"
    bundle.mkdir()
    (bundle / "words.json").write_text("{}", encoding="utf-8")
    assert run(*build_arguments(built, tmp_path / "out", "--resource", bundle)).status == 0
    outer: Path = tmp_path / "out" / "Player.app"
    inner: Path = outer / "Contents" / "Library" / "LoginItems" / "Helper.app"
    shutil.copytree(outer, tmp_path / "copy.app", symlinks=True)
    inner.parent.mkdir(parents=True)
    (tmp_path / "copy.app").rename(inner)
    order: list[Path] = list(signing_order(outer))
    assert inner in order
    assert [path for path in order if path.suffix == ".bundle"] == []


def test_read_only_files_do_not_stop_the_signature(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    licence: Path = tmp_path / "LICENSE"
    licence.write_text("MIT", encoding="utf-8")
    licence.chmod(0o444)
    done: Outcome = run(*build_arguments(built, tmp_path / "out", "--resource", licence))
    assert done.status == 0, done.err
    assert licence.stat().st_mode & 0o777 == 0o444


def test_a_library_that_is_gone(run: Command, mac: Mac, tmp_path: Path) -> None:
    library: Path = link(
        tmp_path / "lib" / "libgone.dylib", "int gone(void) { return 0; }", install_name="@rpath/libgone.dylib"
    )
    program: Path = link(tmp_path / "p", "int gone(void); int main(void) { return gone(); }", libraries=[library])
    words: list[str | Path] = ["build", "--name", "P", "--id", "com.example.p", "--version", "1.0", "--binary", program]
    lost: Outcome = run(*words, "--libraries", "--out", tmp_path / "out")
    assert "links @rpath/libgone.dylib, which cannot be found" in lost.err
    found: Outcome = run(*words, "--libraries", "--library-folder", library.parent, "--out", tmp_path / "out")
    assert found.status == 0, found.err


def test_two_libraries_with_one_name(run: Command, mac: Mac, tmp_path: Path) -> None:
    libraries: list[Path] = [
        link(
            tmp_path / side / "libsame.dylib",
            f"int {side}(void) {{ return 0; }}",
            install_name=f"{tmp_path}/{side}/libsame.dylib",
        )
        for side in ("left", "right")
    ]
    code: str = "int left(void); int right(void); int main(void) { return left() + right(); }"
    program: Path = link(tmp_path / "p", code, libraries=libraries)
    words: list[str | Path] = ["build", "--name", "P", "--id", "com.example.p", "--version", "1.0", "--binary", program]
    assert "two different libraries are called libsame.dylib" in run(*words, "--libraries", "--out", tmp_path).err
