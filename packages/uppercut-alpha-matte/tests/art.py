"""Pictures whose transparency is known, and the renders that would come from them."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray
from uppercut_alpha_matte import Color, Picture, over

WIDTH: Final[int] = 96
HEIGHT: Final[int] = 64
BLACK: Final[Color] = (0, 0, 0)
WHITE: Final[Color] = (255, 255, 255)
BLUE: Final[Color] = (20, 40, 220)
GREEN: Final[Color] = (0, 200, 40)


def ball(x: float = 48, *, red: int = 230) -> Picture:
    """Straight RGBA: an orange disc with a soft edge 8 pixels wide, half transparent on its right side."""
    down, across = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    distance: NDArray[np.float32] = np.hypot(across - x, down - 32).astype(np.float32)
    alpha: NDArray[np.float32] = (np.clip((24 - distance) / 8, 0, 1) * np.where(across > x + 6, 0.5, 1)).astype(np.float32)
    rgba: Picture = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
    rgba[..., 3] = np.round(alpha * 255)
    rgba[..., :3] = np.where(rgba[..., 3:] > 0, np.array((red, 120, 40)), 0)
    return rgba


def store(path: Path, frames: Sequence[Picture], rate: str = "25") -> Path:
    """RGB frames as a video without loss."""
    height, width = frames[0].shape[:2]
    source: list[str] = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", rate, "-i", "-"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *source, "-c:v", "ffv1", str(path)],
        input=b"".join(frame.tobytes() for frame in frames),
        check=True,
    )
    return path


def passes(folder: Path, art: Sequence[Picture], backgrounds: Sequence[Color] = (BLACK, WHITE)) -> list[tuple[Path, Color]]:
    """The same frames rendered over each background."""
    return [
        (store(folder / f"pass-{index}.mkv", [over(frame, background) for frame in art]), background)
        for index, background in enumerate(backgrounds)
    ]


def largest_difference(one: Picture, other: Picture) -> int:
    """How far two straight RGBA pictures look from each other, on a background that neither has seen."""
    grey: Color = (128, 90, 160)
    return int(np.abs(over(one, grey).astype(np.int16) - over(other, grey)).max())
