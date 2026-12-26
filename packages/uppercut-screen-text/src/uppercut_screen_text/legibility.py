"""How tall screen text is for the viewer: cap height from the pixels of an OCR line, and the crop that fixes it."""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np


def cap_height(gray: np.ndarray, box: Sequence[int]) -> int:
    """Cap height in source pixels: from the top of the ink to the baseline inside one line's box. 0 without ink."""
    x0, y0, x1, y1 = box
    crop = gray[max(0, y0):y1, max(0, x0):x1].astype(np.int16)
    if not crop.size or min(crop.shape) < 3:
        return 0
    paper = np.median(np.r_[crop[0], crop[-1], crop[:, 0], crop[:, -1]])
    far = np.abs(crop - paper)
    ink = far > max(30, 0.4 * far.max())
    ink[ink.mean(1) > 0.9] = False  # rules and borders
    ink[:, ink.mean(0) > 0.9] = False
    counts = ink.sum(1)
    if not counts.any():
        return 0
    top = int(np.flatnonzero(counts)[0])
    baseline = int(np.flatnonzero(counts >= 0.35 * counts.max())[-1])  # descender rows hold little ink
    return baseline - top + 1


def punch_in(box, cap: float, min_cap: float, target_width: int, size, crop=None,
             max_enlarge: float = 1.5) -> Optional[list]:
    """[x, y, w, h] of the source that shows `box` with a cap height of at least `min_cap` on the output.

    `box` and `cap` are source pixels inside `crop` (default: the whole `size` frame); `target_width` is how wide the
    crop is drawn. None when a punch-in cannot do it: the source would be enlarged more than `max_enlarge` times, or
    the words would be cut.
    """
    cx, cy, cw, ch = crop or (0, 0, *size)
    needed = min_cap / cap * 1.08  # output px per source px, 8 percent over the floor
    if needed > max_enlarge:
        return None
    width = int(target_width / needed) // 2 * 2
    height = int(width * ch / cw) // 2 * 2
    bx0, by0, bx1, by1 = box[0] + cx, box[1] + cy, box[2] + cx, box[3] + cy
    if width < bx1 - bx0 or width > size[0] or height > size[1]:
        return None
    x = min(max(0, (bx0 + bx1 - width) // 2), size[0] - width)
    y = min(max(0, (by0 + by1 - height) // 2), size[1] - height)
    return [x, y, width, height]
