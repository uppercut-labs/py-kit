"""Finding the app in whatever it comes in, and refusing what is broken."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from uppercut_apple_bundle_audit.cli import main

from .conftest import App, binary


def pack(app: App, target: Path, place: str = "Payload") -> Path:
    """Zips an app the way Xcode and ditto do, with links kept as links."""
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("__MACOSX/Payload/._Shop.app", b"")
        for file in sorted(app.folder.rglob("*")):
            name: str = f"{place}/Shop.app/{file.relative_to(app.folder).as_posix()}".lstrip("/")
            if file.is_symlink():
                link: zipfile.ZipInfo = zipfile.ZipInfo(name)
                link.external_attr = (stat.S_IFLNK | 0o755) << 16
                archive.writestr(link, os.readlink(file))
            elif file.is_file():
                archive.write(file, name)
    return target


@pytest.mark.parametrize("place", ["Payload", ""])
def test_an_ipa_and_a_zip(phone: App, tmp_path: Path, capsys: pytest.CaptureFixture[str], place: str) -> None:
    assert main(["check", str(pack(phone, tmp_path / "Shop.ipa", place))]) == 0
    assert "no problems in 4 parts" in capsys.readouterr().out


def test_a_path_from_the_current_folder(phone: App, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(phone.folder.parent)
    assert main(["check", "Shop.app"]) == 0
    assert "no problems in 4 parts" in capsys.readouterr().out


def test_an_archive_folder(phone: App, tmp_path: Path) -> None:
    applications: Path = tmp_path / "Shop.xcarchive/Products/Applications"
    applications.mkdir(parents=True)
    shutil.move(str(phone.folder), str(applications))
    assert main(["check", str(tmp_path / "Shop.xcarchive")]) == 0


def test_a_mac_framework_with_its_links_is_read_once(mac: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home: str = "Contents/Frameworks/Kit.framework"
    mac.write(f"{home}/Versions/A/Kit", binary("mac-app"))
    mac.set(f"{home}/Versions/A/Resources/Info.plist", CFBundleExecutable="Kit", CFBundleIdentifier="com.example.kit")
    framework: Path = mac.folder / home
    (framework / "Versions/Current").symlink_to("A")
    (framework / "Kit").symlink_to("Versions/Current/Kit")
    (framework / "Resources").symlink_to("Versions/Current/Resources")
    for given in (mac.folder, pack(mac, tmp_path / "Shop.zip", "")):
        assert main(["inspect", str(given)]) == 0
        parts: list[dict[str, object]] = json.loads(capsys.readouterr().out)
        assert [(part["path"], part.get("identifier")) for part in parts] == [(".", "com.example.shop"), (home, "com.example.kit")]


def test_inspect_says_what_is_in_it(phone: App, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", str(phone.folder)]) == 0
    parts: list[dict[str, object]] = json.loads(capsys.readouterr().out)
    watch: dict[str, object] = next(part for part in parts if part["path"] == "Watch/Shop Watch.app")
    programs: object = watch["programs"]
    assert isinstance(programs, list)
    assert (programs[0]["architecture"], programs[0]["platform"], programs[0]["minimumOS"]) == ("arm64_32", "watchOS", "10.0")


def test_nothing_to_check_is_exit_2(phone: App, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "empty").mkdir()
    cut: Path = tmp_path / "cut.ipa"
    cut.write_bytes(pack(phone, tmp_path / "Shop.ipa").read_bytes()[:3000])
    for given in ("empty", "nowhere.app", "cut.ipa"):
        assert main(["check", str(tmp_path / given)]) == 2
    shutil.copytree(phone.folder, tmp_path / "empty/One.app")
    shutil.copytree(phone.folder, tmp_path / "empty/Two.app")
    assert main(["check", str(tmp_path / "empty")]) == 2
    assert "2 apps are in there" in capsys.readouterr().err


@pytest.mark.parametrize("length", [40, 200, 900])
def test_a_program_that_is_cut_off_is_exit_2(phone: App, capsys: pytest.CaptureFixture[str], length: int) -> None:
    phone.write("Frameworks/ShopKit.framework/ShopKit", binary("ios-kit")[:length])
    assert main(["check", str(phone.folder)]) == 2
    assert "Frameworks/ShopKit.framework/ShopKit is a broken Mach-O file" in capsys.readouterr().err


def test_a_universal_program_that_is_cut_off_is_exit_2(mac: App) -> None:
    mac.write("Contents/MacOS/Shop", binary("mac-app")[:-100])
    assert main(["check", str(mac.folder)]) == 2


def test_a_broken_plist_is_exit_2(phone: App) -> None:
    for data in (b"<plist><dict><key>", b"bplist00\xff", b"nothing"):
        phone.write("Info.plist", data)
        assert main(["check", str(phone.folder)]) == 2


def test_a_java_class_is_no_program(phone: App) -> None:
    phone.write("Main.class", b"\xca\xfe\xba\xbe\x00\x00\x00\x41" + b"\0" * 20)
    assert main(["check", str(phone.folder)]) == 0


def test_a_link_out_of_the_archive_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with zipfile.ZipFile(tmp_path / "bad.ipa", "w") as archive:
        link: zipfile.ZipInfo = zipfile.ZipInfo("Payload/Shop.app/Info.plist")
        link.external_attr = (stat.S_IFLNK | 0o755) << 16
        archive.writestr(link, "../../../../etc/passwd")
    assert main(["check", str(tmp_path / "bad.ipa")]) == 2
    assert "points outside the archive" in capsys.readouterr().err


def test_a_name_that_the_terminal_cannot_show(phone: App, tmp_path: Path) -> None:
    app: Path = phone.folder.rename(tmp_path / "\u590f.app")
    environment: dict[str, str] = {**os.environ, "PYTHONIOENCODING": "ascii"}
    for action, said in (("check", "\\u590f.app: no problems"), ("inspect", '"path": "."')):
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-m", "uppercut_apple_bundle_audit", action, str(app)], env=environment, capture_output=True, text=True, check=False
        )
        assert (done.returncode, done.stderr) == (0, "")
        assert said in done.stdout
