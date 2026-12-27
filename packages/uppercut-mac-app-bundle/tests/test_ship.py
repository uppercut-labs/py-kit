"""Checking, installing, packing and notarizing."""

from __future__ import annotations

import hashlib
import io
import json
import plistlib
import tarfile
import zipfile
from pathlib import Path
from typing import Final

import pytest
from uppercut_mac_app_bundle import Signing, sign_app, signing_order

from .conftest import Built, Command, Mac, Outcome, build_arguments, copy_app
from .machos import link

DEVELOPER_ID: Final[str] = "Developer ID Application: Example (TEAM)"


@pytest.fixture
def app(run: Command, mac: Mac, built: Built, tmp_path: Path) -> Path:
    done: Outcome = run(*build_arguments(built, tmp_path / "out"))
    assert done.status == 0, done.err
    return tmp_path / "out" / "Player.app"


def test_a_good_app_passes(run: Command, app: Path) -> None:
    assert run("check", app, "--arch", "arm64").out == f"{app}: nothing wrong\n"


def test_check_reports_everything_at_once(run: Command, app: Path) -> None:
    contents: Path = app / "Contents"
    (contents / "Frameworks" / "libtone.1.dylib").unlink()
    (contents / "Resources" / "away").symlink_to("/usr/share")
    (contents / "Resources" / "notes.txt").write_text("built in /Users/someone/work", encoding="utf-8")
    done: Outcome = run("check", app, "--arch", "arm64", "--arch", "x86_64", "--forbid", "/Users/someone")
    assert done.status == 1
    assert "libband.dylib links @executable_path/../Frameworks/libtone.1.dylib, which is not in the app" in done.err
    assert "Resources/away is a link to /usr/share, which is not in the app" in done.err
    assert "notes.txt holds the text /Users/someone" in done.err
    assert "MacOS/player is arm64, without x86_64" in done.err


@pytest.mark.parametrize(
    ("damage", "text"),
    [
        ("missing", "the program player is not in Contents/MacOS"),
        ("mode", "the program player cannot be run"),
        ("text", "the program player is neither a Mac program nor a script"),
        ("icon", "the icon Gone is not in Contents/Resources"),
        ("key", "Info.plist has no CFBundleIdentifier"),
        ("plist", "Info.plist is damaged"),
        ("folder", "has no Contents/Info.plist, so it is not an app"),
        ("changed", "a sealed resource is missing or invalid"),
    ],
)
def test_check_finds(run: Command, app: Path, damage: str, text: str) -> None:
    program: Path = app / "Contents" / "MacOS" / "player"
    plist: Path = app / "Contents" / "Info.plist"
    info: dict[str, object] = plistlib.loads(plist.read_bytes())
    if damage == "missing":
        program.unlink()
    elif damage == "mode":
        program.chmod(0o644)
    elif damage == "text":
        program.write_text("hello", encoding="utf-8")
    elif damage == "icon":
        plist.write_bytes(plistlib.dumps({**info, "CFBundleIconFile": "Gone"}))
    elif damage == "key":
        plist.write_bytes(plistlib.dumps({key: value for key, value in info.items() if key != "CFBundleIdentifier"}))
    elif damage == "plist":
        plist.write_text("<plist>", encoding="utf-8")
    elif damage == "folder":
        plist.unlink()
    else:
        (app / "Contents" / "Resources" / "new.txt").write_text("added after signing", encoding="utf-8")
    done: Outcome = run("check", app)
    assert done.status == 1
    assert text in done.err


def test_install_replaces_only_the_same_app(run: Command, mac: Mac, app: Path, tmp_path: Path) -> None:
    there: Path = tmp_path / "Applications"
    there.mkdir()
    assert run("install", app, "--to", there).out == f"{there / 'Player.app'}\n"
    (there / "Player.app" / "Contents" / "stale").write_text("old", encoding="utf-8")
    assert run("install", app, "--to", there).status == 0
    assert [path.name for path in there.iterdir()] == ["Player.app"]
    assert not (there / "Player.app" / "Contents" / "stale").exists()
    plist: Path = there / "Player.app" / "Contents" / "Info.plist"
    plist.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.else"}))
    refused: Outcome = run("install", app, "--to", there)
    assert (refused.status, "is com.example.else, not com.example.player" in refused.err) == (1, True)
    assert "is installed there already" in run("install", app, "--to", app.parent).err


def test_a_copy_that_went_wrong_does_not_replace_the_app(run: Command, mac: Mac, app: Path, tmp_path: Path) -> None:
    installed: Path = copy_app(app, tmp_path / "Applications")
    mac.switch("damaging-copy")
    assert run("install", app, "--to", installed.parent).status == 1
    assert run("check", installed).status == 0
    assert [path.name for path in installed.parent.iterdir()] == ["Player.app"]


def test_zip(run: Command, app: Path, tmp_path: Path) -> None:
    done: Outcome = run("zip", app, "--out", tmp_path / "dist")
    archive: Path = tmp_path / "dist" / "Player-1.2.0-macos-arm64.zip"
    assert done.out == f"{archive}\n"
    with zipfile.ZipFile(archive) as packed:
        assert "Player.app/Contents/MacOS/player" in packed.namelist()
    digest: str = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert (tmp_path / "dist" / f"{archive.name}.sha256").read_text(encoding="utf-8") == f"{digest}  {archive.name}\n"
    assert "is not replaced" in run("zip", app, "--out", tmp_path / "dist").err


def test_names_with_accents(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    words: list[str | Path] = ["build", "--name", "Caf\u00e9 \u590f", "--id", "com.example.cafe", "--version", "1.0.0"]
    done: Outcome = run(*words, "--binary", f"{built.helper}=Caf\u00e9", "--out", tmp_path)
    assert done.status == 0, done.err
    app: Path = tmp_path / "Caf\u00e9 \u590f.app"
    # The form of the name that codesign finds again.
    assert plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleExecutable"] == "Cafe\u0301"
    packed: Outcome = run("zip", app, "--out", tmp_path / "dist")
    assert packed.status == 0, packed.err


def test_a_zip_without_the_app_is_removed(run: Command, app: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def write_an_empty_zip(app: Path, archive: Path) -> None:
        zipfile.ZipFile(archive, "w").close()

    monkeypatch.setattr("uppercut_mac_app_bundle.ship.zip_app", write_an_empty_zip)
    done: Outcome = run("zip", app, "--out", tmp_path / "dist")
    assert (done.status, list((tmp_path / "dist").iterdir())) == (1, [])
    assert "did not hold the app" in done.err


def test_disk_image(run: Command, mac: Mac, app: Path, tmp_path: Path) -> None:
    licence: Path = tmp_path / "LICENSE"
    licence.write_text("MIT", encoding="utf-8")
    words: list[str | Path] = ["dmg", app, "--out", tmp_path / "dist", "--add", f"{licence}=LICENSE.txt"]
    done: Outcome = run(*words, "--identity", DEVELOPER_ID)
    image: Path = tmp_path / "dist" / "Player-1.2.0-macos-arm64.dmg"
    assert done.out == f"{image}\n", done.err
    unsigned: bytes = image.read_bytes().rpartition(b"\n#stand-in-signature:")[0]
    with tarfile.open(fileobj=io.BytesIO(unsigned)) as packed:
        root: str = "Player 1.2.0"
        assert packed.getmember(f"{root}/Applications").linkname == "/Applications"
        assert packed.getmember(f"{root}/LICENSE.txt").isfile()
        assert packed.getmember(f"{root}/Player.app/Contents/MacOS/player").mode & 0o111
    assert mac.signed()[-1] == image.name
    assert "cannot go into the disk image" in run("dmg", app, "--out", tmp_path, "--add", f"{licence}=Player.app").err


def test_a_disk_image_that_is_busy(
    run: Command, mac: Mac, app: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    mac.switch("busy", "2")
    assert run("dmg", app, "--out", tmp_path / "dist").status == 0
    mac.switch("busy", "99")
    done: Outcome = run("dmg", app, "--out", tmp_path / "again")
    assert (done.status, "create failed - Resource busy" in done.err) == (1, True)
    assert list((tmp_path / "again").iterdir()) == []


def test_a_disk_image_has_the_name_that_hdiutil_gives_it(run: Command, app: Path, tmp_path: Path) -> None:
    done: Outcome = run("dmg", app, "--out", tmp_path / "dist", "--name", "Player-latest")
    assert (done.status, "needs a name that ends in .dmg" in done.err) == (1, True)


def test_notarize(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path, "--identity", DEVELOPER_ID))
    app: Path = tmp_path / "Player.app"
    done: Outcome = run("notarize", app, "--profile", "example")
    assert done.out == "accepted by Apple, submission 2efe2717-52ef-43a5-96dc-0797e4ca1041\n", done.err
    submit: list[str] = mac.calls("xcrun")[0]
    assert submit[2].endswith("Player.zip") and submit[3:5] == ["--keychain-profile", "example"]
    assert [call[:2] for call in mac.calls("xcrun")[1:]] == [["stapler", "staple"], ["stapler", "validate"]]


def test_the_checksum_follows_the_stapled_image(run: Command, mac: Mac, app: Path, tmp_path: Path) -> None:
    run("dmg", app, "--out", tmp_path, "--name", "p.dmg", "--identity", DEVELOPER_ID)
    before: str = (tmp_path / "p.dmg.sha256").read_text(encoding="utf-8")
    assert run("notarize", tmp_path / "p.dmg", "--profile", "example").status == 0
    digest: str = hashlib.sha256((tmp_path / "p.dmg").read_bytes()).hexdigest()
    assert (tmp_path / "p.dmg.sha256").read_text(encoding="utf-8") == f"{digest}  p.dmg\n" != before


def test_notarize_says_why_apple_refused(run: Command, mac: Mac, built: Built, tmp_path: Path) -> None:
    run(*build_arguments(built, tmp_path, "--identity", DEVELOPER_ID))
    mac.switch("notary", "Invalid")
    done: Outcome = run("notarize", tmp_path / "Player.app", "--profile", "example")
    assert done.status == 1
    assert "Apple answered Invalid" in done.err and "The signature of the binary is invalid." in done.err
    assert "stapler" not in json.dumps(mac.calls("xcrun"))


def test_notarize_refuses_what_cannot_work(run: Command, mac: Mac, app: Path, tmp_path: Path) -> None:
    assert "not signed with a Developer ID" in run("notarize", app, "--profile", "example").err
    assert "For a zip, notarize the app" in run("notarize", tmp_path / "a.zip", "--profile", "example").err
    assert mac.calls("xcrun") == []


def test_an_app_inside_the_app(run: Command, mac: Mac, built: Built, app: Path, tmp_path: Path) -> None:
    """An app inside the app is signed as a whole, after its own program and before the outer app."""
    inner: Path = app / "Contents" / "Library" / "LoginItems" / "Player.app"
    inner.parent.mkdir(parents=True)
    copy_app(app, tmp_path / "copy").rename(inner)
    link(inner / "Contents" / "MacOS" / "zoom", "int main(void) { return 0; }")
    (inner / "Contents" / "MacOS" / "update").write_text("#!/bin/sh\n", encoding="utf-8")
    order: list[str] = [str(path.relative_to(app / "Contents")) for path in signing_order(app)]
    nested: str = "Library/LoginItems/Player.app"
    assert order.index(f"{nested}/Contents/MacOS/zoom") < order.index(nested)
    assert "MacOS/player" not in order
    # codesign takes the path of a bundle's own program for the bundle, and would refuse it: zoom is not signed yet.
    assert f"{nested}/Contents/MacOS/player" not in order
    sign_app(app, Signing())
    assert run("check", app).status == 0


def test_a_framework_is_signed_once_and_before_what_links_it(app: Path) -> None:
    contents: Path = app / "Contents"
    framework: Path = contents / "Frameworks" / "Sound.framework"
    version: Path = framework / "Versions" / "A"
    link(version / "Sound", "int sound(void) { return 0; }", install_name="@rpath/Sound.framework/Versions/A/Sound")
    (version / "Resources").mkdir()
    (version / "Resources" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Sound"}))
    (framework / "Versions" / "Current").symlink_to("A")
    (framework / "Sound").symlink_to("Versions/Current/Sound")
    (framework / "Resources").symlink_to("Versions/Current/Resources")
    link(
        contents / "MacOS" / "aloud",
        "int sound(void); int main(void) { return sound(); }",
        libraries=[version / "Sound"],
        search_paths=["@executable_path/../Frameworks"],
    )
    order: list[str] = [str(path.relative_to(contents)) for path in signing_order(app)]
    assert [name for name in order if "Sound" in name or "aloud" in name] == [
        "Frameworks/Sound.framework",
        "MacOS/aloud",
    ]
