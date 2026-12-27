"""What went wrong when a person or a thing was cut out of a photo."""

from __future__ import annotations

from typing import Final, Literal, NamedTuple, TypeAlias

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from .pixels import MatteError, Picture

Side: TypeAlias = Literal["left", "right", "top"]
_WIDTH: Final[int] = 400
"""The shape is judged at this width: a finger is still there, and a loose hair is not a hole."""


class Defect(NamedTuple):
    """A place to look at, as a box in the picture's own pixels."""

    kind: Literal["hole", "cut"]
    side: Side | None
    box: tuple[int, int, int, int]


def cutout_defects(picture: Picture, *, smallest: float = 0.02) -> list[Defect]:
    """The holes in a cut-out, and the sides that the photo's own edge cut straight. Largest first, holes before cuts.

    `picture` is RGBA, or its alpha alone. A hole is clear and shut in on all sides: a cup the background remover took
    out of a hand, and also the gap between an arm and the body, so look before you fill it. A cut is a run of the
    figure along the left, right or top edge of the photo. The bottom edge is left out, because a portrait ends there.

    `smallest` is the size that counts, as a share of the picture's width.
    """
    if picture.ndim == 3 and picture.shape[2] != 4 or picture.ndim not in (2, 3) or picture.dtype != np.uint8:
        raise MatteError(f"a cut-out is height x width x 4 with 8 bits, or its alpha alone, not {picture.shape} {picture.dtype}")
    alpha: Picture = picture if picture.ndim == 2 else picture[..., 3]
    if alpha.min() > 128:
        raise MatteError("nothing in this picture is transparent, so it was not cut out")
    height, width = alpha.shape
    scale: float = min(1.0, _WIDTH / width)
    size: tuple[int, int] = (max(1, round(width * scale)), max(1, round(height * scale)))
    solid: NDArray[np.bool_] = np.asarray(Image.fromarray(alpha).resize(size, Image.Resampling.BOX)) > 128
    least: float = max(2.0, smallest * size[0])

    def place(left: int, top: int, right: int, bottom: int) -> tuple[int, int, int, int]:
        return (
            round(left / scale),
            round(top / scale),
            min(width, round(right / scale)),
            min(height, round(bottom / scale)),
        )

    holes: list[Defect] = [Defect("hole", None, place(*box)) for box in _holes(solid, least)]
    cuts: list[Defect] = []
    edges: tuple[tuple[Side, NDArray[np.bool_]], ...] = (("left", solid[:, 0]), ("right", solid[:, -1]), ("top", solid[0]))
    for side, edge in edges:
        touching: NDArray[np.intp] = np.flatnonzero(edge)
        if len(touching) < least:
            continue
        first, last = int(touching[0]), int(touching[-1]) + 1
        if side == "top":
            cuts.append(Defect("cut", side, place(first, 0, last, 1)))
        else:
            across: int = 0 if side == "left" else size[0] - 1
            cuts.append(Defect("cut", side, place(across, first, across + 1, last)))
    return [*holes, *sorted(cuts, key=_reach, reverse=True)]


def _reach(defect: Defect) -> int:
    left, top, right, bottom = defect.box
    return max(right - left, bottom - top)


def _holes(solid: NDArray[np.bool_], least: float) -> list[tuple[int, int, int, int]]:
    """The boxes of clear areas that nothing connects to the outside, largest area first."""
    room: Image.Image = Image.fromarray(np.pad(np.where(solid, np.uint8(255), np.uint8(0)), 1)).copy()  # floodfill does nothing on a read-only one
    ImageDraw.floodfill(room, (0, 0), 255)
    found: list[tuple[int, tuple[int, int, int, int]]] = []
    while True:
        clear: NDArray[np.intp] = np.argwhere(np.asarray(room) == 0)
        if not len(clear):
            break
        down, across = clear[0]
        ImageDraw.floodfill(room, (int(across), int(down)), 128)
        inside: NDArray[np.intp] = np.argwhere(np.asarray(room) == 128)
        if len(inside) >= least * least:
            (top, left), (bottom, right) = inside.min(axis=0) - 1, inside.max(axis=0)  # the padding is one pixel
            found.append((len(inside), (int(left), int(top), int(right), int(bottom))))
        room = room.point([255 if value == 128 else value for value in range(256)])
    return [box for _, box in sorted(found, reverse=True)]
