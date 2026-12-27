"""The arithmetic, on art whose transparency is known."""

from __future__ import annotations

import numpy as np
import pytest
from uppercut_alpha_matte import Color, MatteError, Picture, corner_color, difference_matte, key_matte, over, recomposite_error

from .art import BLACK, BLUE, GREEN, WHITE, ball, largest_difference


@pytest.mark.parametrize("backgrounds", [[BLACK, WHITE], [WHITE, BLUE], [BLACK, BLUE, GREEN]])
def test_a_difference_matte_gives_back_the_transparency(backgrounds: list[Color]) -> None:
    art: Picture = ball()
    pictures: list[Picture] = [over(art, background) for background in backgrounds]
    matte: Picture = difference_matte(pictures, backgrounds)
    assert np.abs(matte[..., 3].astype(int) - art[..., 3]).max() <= 2
    assert largest_difference(matte, art) <= 2
    assert recomposite_error(matte, pictures, backgrounds) <= 1.5


def test_the_color_is_straight_and_not_weighted_with_alpha() -> None:
    art: Picture = ball()
    matte: Picture = difference_matte([over(art, BLACK), over(art, WHITE)], [BLACK, WHITE])
    half: tuple[int, int] = (32, 60)
    assert art[half].tolist() == [230, 120, 40, 128]
    assert np.allclose(matte[half], [230, 120, 40, 128], atol=2)
    assert matte[0, 0].tolist() == [0, 0, 0, 0]


def test_a_colored_glow_that_only_adds_light_keeps_its_look_over_black() -> None:
    glow: Picture = np.zeros((8, 8, 3), np.uint8)
    glow[..., 0] = 100
    lit: list[Picture] = [glow, np.full((8, 8, 3), 255, np.uint8)]
    matte: Picture = difference_matte(lit, [BLACK, WHITE])
    assert over(matte, BLACK)[4, 4].tolist() == [100, 0, 0]


def test_pictures_that_are_not_aligned_give_a_large_error() -> None:
    pictures: list[Picture] = [over(ball(48), BLACK), over(ball(51), WHITE)]
    backgrounds: list[Color] = [BLACK, WHITE]
    assert recomposite_error(difference_matte(pictures, backgrounds), pictures, backgrounds) > 20


def test_snap_clears_the_noise_of_lossy_pictures() -> None:
    noise: np.random.Generator = np.random.default_rng(1)
    art: Picture = ball()
    pictures: list[Picture] = [
        np.clip(over(art, background).astype(int) + noise.integers(-1, 2, (*art.shape[:2], 3)), 0, 255).astype(np.uint8)
        for background in (BLACK, WHITE)
    ]
    assert difference_matte(pictures, [BLACK, WHITE])[:8, :8, 3].any()
    assert not difference_matte(pictures, [BLACK, WHITE], snap=0.02)[:8, :8, 3].any()


def test_pictures_that_cannot_work_are_refused() -> None:
    art: Picture = over(ball(), BLACK)
    with pytest.raises(MatteError, match="must differ"):
        difference_matte([art, art], [BLACK, (3, 3, 3)])
    with pytest.raises(MatteError, match="96x64, 95x64"):
        difference_matte([art, art[:, :95]], [BLACK, WHITE])
    with pytest.raises(MatteError, match="two or more"):
        difference_matte([art], [BLACK])
    with pytest.raises(MatteError, match="height x width x 3"):
        difference_matte([ball(), ball()], [BLACK, WHITE])


def spill(matte: Picture, key: Color) -> float:
    """How much the colors at the soft edge lean toward the key's hue, at most, weighted with alpha."""
    edge: Picture = matte[(matte[..., 3] > 0) & (matte[..., 3] < 255)]
    lean: np.ndarray[tuple[int], np.dtype[np.float64]] = np.array(key) - np.mean(key)
    return float(((edge[:, :3] @ lean) / np.linalg.norm(lean) * edge[:, 3] / 255).max())


@pytest.mark.parametrize("method", ["hue", "distance"])
def test_a_key_leaves_none_of_its_color_in_the_edges(method: str) -> None:
    art: Picture = ball()
    art[..., :3] = np.where(art[..., 3:] > 0, 128, 0)  # Grey art has no lean of its own.
    shot: Picture = over(art, GREEN)
    matte: Picture = key_matte(shot, GREEN, method="hue" if method == "hue" else "distance")
    assert spill(np.dstack([shot, art[..., 3]]), GREEN) > 35
    assert spill(matte, GREEN) < 2
    if method == "hue":
        assert largest_difference(matte, art) <= 3


def test_a_grey_key_uses_distance_by_itself_and_refuses_hue() -> None:
    art: Picture = ball()
    matte: Picture = key_matte(over(art, WHITE), WHITE)
    assert matte[32, 40, 3] == 255 and matte[0, 0, 3] == 0
    with pytest.raises(MatteError, match="no hue"):
        key_matte(over(art, WHITE), WHITE, method="hue")
    with pytest.raises(MatteError, match="hard"):
        key_matte(over(art, WHITE), WHITE, soft=0.5, hard=0.1)


def test_the_corners_tell_the_background() -> None:
    assert corner_color(over(ball(), BLUE)) == BLUE
