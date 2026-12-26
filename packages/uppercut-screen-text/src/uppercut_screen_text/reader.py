"""OCR for video frames: RapidOCR (PP-OCRv6 small) on ONNX Runtime, read as tiles with a cache.

The detector misses small text on a large, mostly empty frame, so every large frame is read as overlapping tiles.
A tile whose pixels did not change is not read again: in a screen recording only the tiles that move cost anything.
The measured figures are in the README.
"""
from __future__ import annotations

from collections import deque
from typing import Callable, List, NamedTuple, Optional, Tuple

import numpy as np

TILE_WIDTH, TILE_HEIGHT, OVERLAP_X, OVERLAP_Y = 1060, 570, 200, 60


class Line(NamedTuple):
    text: str
    box: Tuple[int, int, int, int]  # x0, y0, x1, y1 in frame pixels
    score: float


Engine = Callable[[np.ndarray], List[Line]]
_rapidocr = None


def rapidocr_engine(tile: np.ndarray) -> List[Line]:
    """The lines on one 8-bit gray picture. The models load on first use."""
    global _rapidocr
    if _rapidocr is None:
        from rapidocr import RapidOCR

        _rapidocr = RapidOCR(params={"Global.log_level": "critical", "Global.use_cls": False})
    result = _rapidocr(np.dstack([tile] * 3))
    if result.boxes is None:
        return []
    lines = []
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        lines.append(Line(text, (int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1), float(score)))
    return lines


def spans(size: int, tile: int, overlap: int) -> List[Tuple[int, int]]:
    """[(start, length)] covering `size` with evenly spaced tiles; neighbours share at least `overlap` pixels."""
    if size <= tile * 1.3:
        return [(0, size)]
    count = -(-(size - overlap) // (tile - overlap))
    return [(round(i * (size - tile) / (count - 1)), tile) for i in range(count)]


def _same_line(a, b) -> bool:
    """True when most of the smaller box lies inside the other: one line seen by two tiles."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w > 0 and h > 0 and w * h > 0.8 * smaller


class Reader:
    """`reader(gray)` returns the frame's lines, reusing the readings of tiles that did not change."""

    def __init__(self, engine: Optional[Engine] = None):
        self.engine = engine or rapidocr_engine
        self.runs = 0
        self._seen: dict = {}

    def _tile(self, key, tile: np.ndarray) -> List[Line]:
        cache = self._seen.setdefault(key, deque(maxlen=3))  # 3: a blinking cursor alternates between pictures
        for other, lines in cache:
            # fewer than 8 pixels differ by more than 6 levels: compression noise. A looser limit kept the reading of
            # an earlier picture while faint or fading text became readable.
            if np.count_nonzero((np.maximum(tile, other) - np.minimum(tile, other)) > 6) < 8:
                return lines
        if int(tile.max()) - int(tile.min()) < 16:  # nothing here has the contrast to be read
            lines = []
        else:
            self.runs += 1
            lines = self.engine(tile)
        cache.appendleft((tile.copy(), lines))
        return lines

    def __call__(self, gray: np.ndarray) -> List[Line]:
        height, width = gray.shape
        out: List[Line] = []
        for top, th in spans(height, TILE_HEIGHT, OVERLAP_Y):
            for left, tw in spans(width, TILE_WIDTH, OVERLAP_X):
                for text, (x0, y0, x1, y1), score in self._tile((height, width, top, left),
                                                                gray[top:top + th, left:left + tw]):
                    line = Line(text, (x0 + left, y0 + top, x1 + left, y1 + top), score)
                    twin = next((i for i, other in enumerate(out) if _same_line(other.box, line.box)), None)
                    if twin is None:
                        out.append(line)
                    elif len(text) > len(out[twin].text):  # keep the whole line, not the part a tile edge cut off
                        out[twin] = line
        return out
