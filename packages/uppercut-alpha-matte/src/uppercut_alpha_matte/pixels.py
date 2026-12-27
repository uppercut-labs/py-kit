"""Transparency from flat backgrounds: the pixel arithmetic. Every RGBA picture that goes in or out is straight alpha."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final, Literal, TypeAlias

import numpy as np
from numpy.typing import NDArray

Color: TypeAlias = tuple[int, int, int]
Picture: TypeAlias = NDArray[np.uint8]
KeyMethod: TypeAlias = Literal["hue", "distance"]
_Plane: TypeAlias = NDArray[np.float32]

SMALLEST_BACKGROUND_DIFFERENCE: Final[int] = 8
FAINTEST_HUE: Final[float] = 10.0
"""A key color whose channels are closer to their mean than this is a grey, and a grey has no hue to key on."""
CORNER_SHARE: Final[float] = 0.02


class MatteError(ValueError):
    """The pictures cannot give a matte; the message says why."""


def difference_matte(pictures: Sequence[Picture], backgrounds: Sequence[Color], *, snap: float = 0.0) -> Picture:
    """The transparency of one picture that was rendered over two or more flat backgrounds.

    Every render is a*F + (1-a)*B with the same a and F, so what changes between two of them is (1-a) times what
    changes between their backgrounds. (1-a) is the least-squares fit over all pairs and channels.

    Light that is added to the background, such as a glow, is not covered by that rule. Its alpha is raised until its
    color fits, so it looks as it should over a dark background instead of getting dimmer or vanishing.

    `snap` turns alpha below it to 0 and above 1 minus it to 1, for pictures that were stored with loss.
    """
    if len(pictures) < 2 or len(pictures) != len(backgrounds):
        raise MatteError("a difference matte needs two or more pictures and the background color of each")
    if len({picture.shape for picture in pictures}) > 1:
        raise MatteError(f"the pictures differ in size: {', '.join(_size(picture) for picture in pictures)}")
    planes: list[_Plane] = [_rgb(picture) for picture in pictures]
    flats: list[_Plane] = [np.array(background, np.float32) for background in backgrounds]
    shown: _Plane = np.zeros(planes[0].shape[:2], np.float32)
    weight: float = 0.0
    for later in range(len(planes)):
        for earlier in range(later):
            step: _Plane = flats[later] - flats[earlier]
            if float(np.abs(step).max()) < SMALLEST_BACKGROUND_DIFFERENCE:
                raise MatteError(f"the backgrounds must differ, and {backgrounds[earlier]} and {backgrounds[later]} do not")
            shown += (planes[later] - planes[earlier]) @ step
            weight += float(step @ step)
    shown = np.clip(shown / weight, 0, 1)
    # The color comes from the darkest render alone: light that was added to a bright background is clipped there.
    darkest: int = min(range(len(flats)), key=lambda index: float(flats[index].sum()))
    weighted: _Plane = np.clip(planes[darkest] - shown[..., None] * flats[darkest], 0, 255)
    alpha: _Plane = np.maximum(1 - shown, weighted.max(axis=2) / 255)
    return _join(weighted, alpha, snap)


def key_matte(
    picture: Picture,
    color: Color,
    *,
    method: KeyMethod | None = None,
    soft: float = 0.04,
    hard: float = 0.25,
    snap: float = 0.0,
) -> Picture:
    """The transparency of a picture over one key color, with the key taken out of its edges.

    "hue" lets alpha fall as a pixel leans toward the hue of the key. It is the choice for a colored key.
    "distance" lets alpha rise from 0 at `soft` to 1 at `hard`, as shares of the distance from black to white. It is
    the only choice for a grey key. Left out, the method follows from the key.

    One background cannot tell a pale edge from a half transparent one, and anything in the picture that has the color
    of the key goes too. Render over two backgrounds and use `difference_matte` when you can.
    """
    plane: _Plane = _rgb(picture)
    flat: _Plane = np.array(color, np.float32)
    lean: _Plane = flat - flat.mean()
    strength: float = float(np.linalg.norm(lean))
    chosen: KeyMethod = method or ("hue" if strength >= FAINTEST_HUE else "distance")
    if chosen == "hue":
        if strength < FAINTEST_HUE:
            raise MatteError(f"{color} is a grey, which has no hue to key on; use the distance method")
        alpha: _Plane = 1 - np.clip(plane @ lean / float(flat @ lean), 0, 1)
        return _join(np.clip(plane - (1 - alpha[..., None]) * flat, 0, None), alpha, snap)
    if not 0 <= soft < hard:
        raise MatteError("soft is 0 or more, and hard is more than soft")
    distance: _Plane = (np.linalg.norm(plane - flat, axis=2) / (255 * math.sqrt(3))).astype(np.float32)
    alpha = np.clip((distance - soft) / (hard - soft), 0, 1)
    weighted: _Plane = np.clip(plane - (1 - alpha[..., None]) * flat, 0, None)
    if strength > 0:
        hue: _Plane = lean / strength
        is_edge: NDArray[np.bool_] = (alpha > 0) & (alpha < 1)
        spill: _Plane = np.where(is_edge, np.maximum(weighted @ hue, 0), np.float32(0))
        weighted = np.clip(weighted - spill[..., None] * hue, 0, None)
    return _join(weighted, alpha, snap)


def over(rgba: Picture, background: Color) -> Picture:
    """The picture as it looks on a flat background."""
    alpha: _Plane = rgba[..., 3:].astype(np.float32) / np.float32(255)
    flat: _Plane = np.array(background, np.float32)
    shown: _Plane = flat + (rgba[..., :3].astype(np.float32) - flat) * alpha
    return (shown + 0.5).astype(np.uint8)


def recomposite_error(rgba: Picture, pictures: Sequence[Picture], backgrounds: Sequence[Color]) -> float:
    """How far the matte, laid back over each background, is from the picture it came from, 0 to 255.

    It is the worst channel's 99th percentile. Two renders that are a few pixels or a frame apart give a large one.
    """
    worst: float = 0.0
    for picture, background in zip(pictures, backgrounds, strict=True):
        off: _Plane = np.abs(over(rgba, background).astype(np.float32) - picture)
        worst = max(worst, *(float(np.percentile(off[..., channel], 99)) for channel in range(3)))
    return worst


def corner_color(picture: Picture) -> Color:
    """The background color, as the median of the four corners."""
    side: int = max(4, int(min(picture.shape[:2]) * CORNER_SHARE))
    corners: list[Picture] = [picture[:side, :side], picture[:side, -side:], picture[-side:, :side], picture[-side:, -side:]]
    red, green, blue = np.median(np.concatenate([corner.reshape(-1, 3) for corner in corners]), axis=0)
    return round(float(red)), round(float(green)), round(float(blue))


def _join(premultiplied: _Plane, alpha: _Plane, snap: float) -> Picture:
    """Straight RGBA from color that is already weighted with alpha. Clear pixels are black, so they cannot tint an edge."""
    snapped: _Plane = np.where(alpha < snap, 0, np.where(alpha > 1 - snap, 1, alpha)).astype(np.float32)
    # Rounded alpha first: the color must fit the alpha that is stored.
    whole: _Plane = np.floor(snapped * 255 + 0.5)
    weighted: _Plane = np.where(whole[..., None] > 0, premultiplied * 255 / np.maximum(whole[..., None], 1), 0)
    return np.dstack([np.floor(np.clip(weighted, 0, 255) + 0.5), whole]).astype(np.uint8)


def _rgb(picture: Picture) -> _Plane:
    if picture.ndim != 3 or picture.shape[2] != 3 or picture.dtype != np.uint8:
        raise MatteError(f"a picture is height x width x 3 with 8 bits, not {picture.shape} {picture.dtype}")
    return picture.astype(np.float32)


def _size(picture: Picture) -> str:
    return f"{picture.shape[1]}x{picture.shape[0]}"
