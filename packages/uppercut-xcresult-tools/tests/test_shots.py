"""Exporting screenshots. The manifest has the shape of a real one from Xcode 27."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Final

import pytest
from uppercut_xcresult_tools import ShotError, export_shots
from uppercut_xcresult_tools.cli import main

from .conftest import PNG

UUID: Final[str] = "7A6B5C4D-1111-4222-8333-444455556666"


def attachments(folder: Path, *names: str, test: str = "CartTests/testPay()", data: bytes = PNG) -> Path:
    folder.mkdir(exist_ok=True)
    manifest: Path = folder / "manifest.json"
    entries: list[object] = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else []
    items: list[dict[str, object]] = []
    for name in names:
        exported: str = f"{len(entries)}-{len(items)}{Path(name).suffix}"
        (folder / exported).write_bytes(data)
        items.append(
            {
                "configurationName": "Test Scheme Action",
                "deviceId": "0B1C2D3E-0000-4000-8000-00000000000A",
                "deviceName": "Shop iPhone",
                "exportedFileName": exported,
                "isAssociatedWithFailure": False,
                "suggestedHumanReadableName": name,
                "timestamp": 1790000000.5,
            }
        )
    entries.append({"attachments": items, "testIdentifier": test, "testIdentifierURL": "test://com.apple.xcode/Shop/ShopUITests/CartTests/testPay"})
    manifest.write_text(json.dumps(entries), encoding="utf-8")
    return folder


def test_the_name_of_the_test_comes_back(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"cart-empty_0_{UUID}.png", f"Home 2.0_1_{UUID}.png", "log_0.txt")
    files: list[Path] = export_shots(source, tmp_path / "out")
    assert sorted(file.name for file in files) == ["Home 2.0.png", "cart-empty.png"]
    assert files[0].read_bytes() == PNG


def test_a_pattern_chooses_and_renames(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"evidence-cart_0_{UUID}.png", f"UI Snapshot_0_{UUID}.png")
    files: list[Path] = export_shots(source, tmp_path / "out", name="evidence-([a-z]+)")
    assert [file.name for file in files] == ["cart.png"]


def test_two_shots_with_one_name_are_refused_and_nothing_is_written(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png", f"home_0_{UUID}.png")
    attachments(source, f"cart_0_{UUID.lower()}.png", test="CartTests/testAgain()")
    assert main(["shots", str(source), "--out", str(tmp_path / "out")]) == 1
    assert 'named "cart": one in CartTests/testPay(), one in CartTests/testAgain()' in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_one_test_can_be_chosen(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png")
    attachments(source, f"cart_0_{UUID}.png", test="CartTests/testAgain()")
    assert len(export_shots(source, tmp_path / "out", test="CartTests/testAgain")) == 1


def test_no_match_fails(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png")
    assert main(["shots", str(source), "--out", str(tmp_path / "out"), "--name", "tv-.*"]) == 1
    assert main(["shots", str(attachments(tmp_path / "none")), "--out", str(tmp_path / "out")]) == 1


@pytest.mark.parametrize("data", [b"", PNG[:-9], b"\xff\xd8 a jpeg with the wrong ending"])
def test_a_broken_picture_fails(tmp_path: Path, data: bytes) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png", data=data)
    with pytest.raises(ShotError, match="not a whole PNG"):
        export_shots(source, tmp_path / "out")


def test_a_missing_file_fails(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png")
    (source / "0-0.png").unlink()
    with pytest.raises(ShotError, match="missing"):
        export_shots(source, tmp_path / "out")


def test_a_manifest_cannot_reach_outside_its_folder(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"cart_0_{UUID}.png")
    manifest: Path = source / "manifest.json"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"0-0.png"', '"../secret.png"'), encoding="utf-8")
    assert main(["shots", str(source), "--out", str(tmp_path / "out")]) == 2


@pytest.mark.usefixtures("mac")
def test_a_bundle_with_a_heic_becomes_a_png(bundle: Path, tmp_path: Path) -> None:
    attachments(bundle / "attachments", f"cart_0_{UUID}.heic", data=b"heic")
    assert export_shots(bundle, tmp_path / "out")[0].read_bytes() == PNG


def test_a_folder_that_is_no_export_is_exit_2(tmp_path: Path) -> None:
    assert main(["shots", str(tmp_path), "--out", str(tmp_path / "out")]) == 2


def test_files_already_there_stay_unless_they_have_the_same_name(tmp_path: Path) -> None:
    out: Path = tmp_path / "out"
    out.mkdir()
    shutil.copy(__file__, out / "kept.png")
    export_shots(attachments(tmp_path / "in", f"cart_0_{UUID}.png"), out)
    assert sorted(file.name for file in out.iterdir()) == ["cart.png", "kept.png"]


def test_names_that_a_mac_takes_for_one_file_are_refused(tmp_path: Path) -> None:
    source: Path = attachments(tmp_path / "in", f"Cart_0_{UUID}.png", f"cart_1_{UUID}.png")
    with pytest.raises(ShotError, match='two screenshots are named "cart"'):
        export_shots(source, tmp_path / "out")
