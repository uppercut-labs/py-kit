"""Every-other-frame jitter: a picture that shakes by a fraction of a pixel at the frame rate."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

import numpy as np


class Shake(NamedTuple):
    pixels: float   # size of the shift that changes sign on every frame
    share: float    # how much of the frame-to-frame unsteadiness that is, 0-1

    def visible(self, limit: float = 0.1) -> bool:
        return self.pixels >= limit and self.share >= 0.6


def detailed_square(frame: np.ndarray, most: int = 512) -> tuple[int, int, int]:
    """Top, left and size of the most detailed power-of-two square of a frame."""
    h, w = frame.shape
    size = 1 << int(np.log2(min(h, w, most)))
    f = frame.astype(np.float32)
    busy = np.abs(np.diff(f, axis=1))[:-1] + np.abs(np.diff(f, axis=0))[:, :-1]
    spots = [(int(y), int(x)) for y in np.linspace(0, h - size, 5) for x in np.linspace(0, w - size, 7)]
    top, left = max(spots, key=lambda p: busy[p[0]:p[0] + size, p[1]:p[1] + size].mean())
    return top, left, size


def shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """(x, y) movement in pixels between two square pictures, by phase correlation with a sub-pixel peak."""
    n = a.shape[0]
    window = np.outer(np.hanning(n), np.hanning(n))
    cross = np.fft.fft2((a - a.mean()) * window) * np.conj(np.fft.fft2((b - b.mean()) * window))
    c = np.real(np.fft.ifft2(cross / (np.abs(cross) + 1e-9)))
    row, column = np.unravel_index(np.argmax(c), c.shape)

    def between(before: float, after: float, top: float) -> float:
        d = before - 2 * top + after
        return 0.0 if d == 0 else 0.5 * (before - after) / d

    y = row + between(c[row - 1, column], c[(row + 1) % n, column], c[row, column])
    x = column + between(c[row, column - 1], c[row, (column + 1) % n], c[row, column])
    return float(x - n if x > n / 2 else x), float(y - n if y > n / 2 else y)


def alternation(shifts: Sequence[tuple[float, float]]) -> Shake:
    """The part of a shift series that flips sign on every frame, after the smooth camera move is taken out."""
    best = Shake(0.0, 0.0)
    for s in np.asarray(shifts, float).T:
        smooth = np.convolve(np.pad(s, 2, mode="edge"), [1 / 8, 1 / 4, 1 / 4, 1 / 4, 1 / 8], "valid")   # zero at the frame rate
        rest = s - smooth
        size = float(np.median(np.abs(rest)))   # medians: one bad match between two frames changes nothing
        amount = abs(float(np.median(rest * (-1.0) ** np.arange(len(rest)))))
        best = max(best, Shake(amount, amount / (size + 1e-9)))
    return best


def shake(frames: Iterable[np.ndarray], *, fewest: int = 9) -> Shake:
    """Jitter over a run of full-size 8-bit luma frames from one shot (24 or so). A pan, a handheld sway and footage at half
    the frame rate, which shows each picture twice, all measure near zero."""
    kept: list[np.ndarray] = []
    for f in frames:
        if not kept or np.abs(f[::4, ::4].astype(np.int16) - kept[-1][::4, ::4]).mean() > 0.05:
            kept.append(f)
    if len(kept) < fewest:
        return Shake(0.0, 0.0)
    top, left, size = detailed_square(kept[0])
    squares = [f[top:top + size, left:left + size].astype(np.float32) for f in kept]
    if squares[0].std() < 2:
        return Shake(0.0, 0.0)
    return alternation([shift(a, b) for a, b in zip(squares, squares[1:])])
