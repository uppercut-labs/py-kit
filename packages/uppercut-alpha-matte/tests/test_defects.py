"""Figures drawn here, with a known hole or a known cut."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from uppercut_alpha_matte import MatteError, Picture, cutout_defects
from uppercut_alpha_matte.cli import main


def figure(*holes: tuple[int, int, int, int], left: int = 0, top: int = 0) -> Picture:
    """A head over shoulders that run out of the bottom of the photo, with holes, and the photo cropped at left and top."""
    alpha: Image.Image = Image.new("L", (800, 1000), 0)
    pen: ImageDraw.ImageDraw = ImageDraw.Draw(alpha)
    pen.ellipse((280, 60, 520, 400), fill=255)
    pen.rounded_rectangle((120, 380, 680, 1100), 150, fill=255)
    for hole in holes:
        pen.ellipse(hole, fill=0)
    return np.asarray(alpha.crop((left, top, 800, 1000)))


def near(found: tuple[int, ...], true: tuple[int, ...]) -> bool:
    return max(abs(a - b) for a, b in zip(found, true, strict=True)) <= 6


def test_a_whole_figure_is_clean() -> None:
    assert cutout_defects(figure()) == []


def test_every_hole_is_found_where_it_is_and_the_largest_comes_first() -> None:
    found = cutout_defects(figure((340, 450, 430, 560), (560, 700, 600, 740)))
    assert [defect.kind for defect in found] == ["hole", "hole"]
    assert near(found[0].box, (340, 450, 431, 561))
    assert near(found[1].box, (560, 700, 601, 741))


def test_a_speck_is_not_a_hole() -> None:
    assert cutout_defects(figure((400, 500, 410, 510))) == []
    assert len(cutout_defects(figure((400, 500, 410, 510)), smallest=0.005)) == 1


def test_sides_that_the_photo_cut_are_found() -> None:
    (left,) = cutout_defects(figure(left=200))
    assert (left.kind, left.side) == ("cut", "left")
    assert near(left.box, (0, 393, 2, 1000))
    (top,) = cutout_defects(figure(top=200))
    assert (top.side, top.box[1]) == ("top", 0)
    assert near(top.box, (282, 0, 519, 2))


def test_rgba_is_read_by_its_alpha_and_a_photo_is_refused() -> None:
    alpha: Picture = figure((340, 450, 430, 560))
    rgba: Picture = np.dstack([np.zeros((*alpha.shape, 3), np.uint8), alpha])
    assert cutout_defects(rgba) == cutout_defects(alpha)
    with pytest.raises(MatteError, match="not cut out"):
        cutout_defects(np.full((40, 40), 255, np.uint8))
    with pytest.raises(MatteError, match="height x width x 4"):
        cutout_defects(rgba[..., :3])


def test_the_command_names_each_place(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for name, alpha in (("clean", figure()), ("holed", figure((340, 450, 430, 560), left=200))):
        Image.fromarray(np.dstack([np.zeros((*alpha.shape, 3), np.uint8), alpha])).save(tmp_path / f"{name}.png")
    assert main(["defects", str(tmp_path / "clean.png"), str(tmp_path / "holed.png")]) == 0
    clean, hole, cut = capsys.readouterr().out.splitlines()
    assert clean.endswith("clean.png: no holes, no straight cuts")
    assert "holed.png: hole, " in hole and " at 1" in hole
    assert "holed.png: cut straight by the left edge" in cut
    Image.new("RGB", (30, 30)).save(tmp_path / "photo.png")
    assert main(["defects", str(tmp_path / "photo.png")]) == 1
    assert "not cut out" in capsys.readouterr().err
