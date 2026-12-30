"""Every-other-frame jitter: a picture that shakes by a fraction of a pixel at the frame rate.

A render that jitters moves the whole picture: every textured part of it takes the same step, back and forth. A dancer, a cape or
a flame can alternate as well, but each part goes its own way. So the shift is measured in a grid of squares, and the shake is
the one step that the largest group of squares has in common."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import numpy as np

from . import media

ROWS, COLUMNS = 5, 8   # squares down and across a wide picture, the other way round on a tall one
# Measured on 176 windows of two music videos filmed inside games, as they are and shaken by one pixel and by half of one.
TOGETHER = 0.35        # share of the picture that has to take the same step: honest at most 0.25, shaken 0.45 and up but for two
IN_TURN = 1.9          # how far beyond chance the frame pairs go back and forth in turn, in standard errors: 17 of 24, 7 of 8
LEAST_TEXTURE = 0.25   # standard deviation under the window, of 255
SURE_TEXTURE = 4.0     # from here on a square counts in full: an encoder freezes a faint gradient while the picture shakes
SMOOTH = 1 / 8, 1 / 4, 1 / 4, 1 / 4, 1 / 8   # weights with no answer at the frame rate


class Shake(NamedTuple):
    pixels: float         # size of the shift that changes sign on every frame
    share: float          # how much of the picture (of `shake`) or of the unsteadiness (of `alternation`) that is, 0-1
    needed: float = 0.6   # the share that makes it jitter

    def visible(self, limit: float = 0.1) -> bool:
        return self.pixels >= limit and self.share >= self.needed


def detailed_square(frame: np.ndarray, most: int = 512) -> tuple[int, int, int]:
    """Top, left and size of the most detailed power-of-two square of a frame."""
    h, w = frame.shape
    size = 1 << int(np.log2(min(h, w, most)))
    f = frame.astype(np.float32)
    busy = np.abs(np.diff(f, axis=1))[:-1] + np.abs(np.diff(f, axis=0))[:, :-1]
    spots = [(int(y), int(x)) for y in np.linspace(0, h - size, 5) for x in np.linspace(0, w - size, 7)]
    top, left = max(spots, key=lambda p: busy[p[0]:p[0] + size, p[1]:p[1] + size].mean())
    return top, left, size


def spectra(squares: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The phases of each (count, size, size) picture under a Hann window, and how much texture the window sees."""
    window = np.hanning(squares.shape[-1]).astype(np.float32)
    seen = (squares - squares.mean(axis=(1, 2), keepdims=True, dtype=np.float32)) * window[:, None] * window
    spectrum = np.fft.rfft2(seen)
    return spectrum / (np.abs(spectrum) + 1e-9), seen.std(axis=(1, 2))


def shifts(a: np.ndarray, b: np.ndarray, size: int) -> np.ndarray:
    """(x, y) movement in pixels between two sets of phases, by phase correlation with a sub-pixel peak."""
    c = np.fft.irfft2(a * np.conj(b), s=(size, size))
    k = np.arange(len(c))
    row, column = np.divmod(c.reshape(len(c), -1).argmax(axis=1), size)
    top = c[k, row, column]

    def between(before: np.ndarray, after: np.ndarray) -> np.ndarray:
        d = before - 2 * top + after
        return np.where(d == 0, 0.0, 0.5 * (before - after) / np.where(d == 0, 1, d))

    y = row + between(c[k, row - 1, column], c[k, (row + 1) % size, column])
    x = column + between(c[k, row, column - 1], c[k, row, (column + 1) % size])
    return np.stack([np.where(x > size / 2, x - size, x), np.where(y > size / 2, y - size, y)], axis=1)


def shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """(x, y) movement in pixels between two square pictures."""
    x, y = shifts(spectra(a[None])[0], spectra(b[None])[0], a.shape[0])[0]
    return float(x), float(y)


def unsteady(series: np.ndarray) -> np.ndarray:
    """What is left of a (pairs, ...) series once the smooth camera move is taken out."""
    pad = np.pad(series, [(2, 2)] + [(0, 0)] * (series.ndim - 1), mode="edge")
    return series - sum(w * pad[k:len(pad) - 4 + k] for k, w in enumerate(SMOOTH))


def back_and_forth(series: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The signed part of a series that flips on every frame, and how far the frames scatter around it. Medians: one bad match
    between two frames changes nothing."""
    rest = unsteady(series)
    flips = rest * ((-1.0) ** np.arange(len(rest))).reshape(-1, *[1] * (series.ndim - 1))
    amount = np.median(flips, axis=0)
    return amount, np.median(np.abs(flips - amount), axis=0)


def alternation(series: Sequence[tuple[float, float]]) -> Shake:
    """The part of one shift series that flips sign on every frame, and how much of its unsteadiness that is."""
    s = np.asarray(series, float)
    amounts, sizes = np.abs(back_and_forth(s)[0]), np.median(np.abs(unsteady(s)), axis=0)
    return max(Shake(float(a), float(a / (size + 1e-9))) for a, size in zip(amounts, sizes))


def common_step(series: np.ndarray, texture: np.ndarray) -> Shake:
    """The back-and-forth step that the largest group of squares shares, from (pairs, squares, 2) shifts. A square counts for
    less the more its own series scatters, and the fainter its texture. A group under half of the picture also has to stand
    clear of that scatter, over sixteen pairs or more: in nine frames a faint reflection, or a third of a whip pan,
    goes back and forth by chance."""
    steps, scatter = back_and_forth(series)
    spread = np.hypot(*scatter.T)
    weight = np.minimum(texture / SURE_TEXTURE, 1) / (spread + 0.05)
    apart = np.hypot(*(steps[:, None] - steps[None]).transpose(2, 0, 1))
    together = apart <= np.maximum(0.25 * np.hypot(*steps.T), 0.04)[:, None]
    shares = together @ weight / weight.sum()
    group, share = together[int(shares.argmax())], float(shares.max())
    if group.sum() < min(2, len(group)):
        return Shake(0.0, 0.0, TOGETHER)
    step = np.average(steps[group], axis=0, weights=weight[group])
    pixels = float(np.hypot(*step))
    turns = (np.median(unsteady(series)[:, group], axis=1) @ step) * (-1.0) ** np.arange(len(series)) > 0
    if (2 * turns.mean() - 1) * np.sqrt(len(turns)) < IN_TURN:   # a handheld sway manages 16 of 24
        return Shake(0.0, share, TOGETHER)
    error = 1.85 * np.average(spread[group], weights=weight[group]) / np.sqrt(len(series))   # of a median, from the median deviation
    return Shake(pixels, share, TOGETHER if pixels >= error and len(series) >= 16 else 0.5)


def grid(height: int, width: int) -> tuple[int, list[tuple[int, int]]]:
    """Size, and top and left of each square: a quarter of the short side, so a square sees as much of the scene in 4K as in HD."""
    short = min(height, width)
    size = max(1 << int(np.log2(short / 4)), 1 << int(np.log2(min(short, 128))))
    rows, columns = (ROWS, COLUMNS) if width >= height else (COLUMNS, ROWS)
    return size, [(int(y), int(x)) for y in np.linspace(0, height - size, rows) for x in np.linspace(0, width - size, columns)]


def shown_again(a: np.ndarray, b: np.ndarray) -> bool:
    """The same picture twice, as in footage at half the frame rate, give or take the encoder. In a flat design a shake changes
    very few pixels, by a lot."""
    apart = lambda part: np.abs(a[part].astype(np.int16) - b[part])
    return apart(np.s_[::4, ::4]).mean() <= 0.05 and all((apart(part) > 16).mean() < 1e-5 for part in (np.s_[::4], np.s_[:, ::4]))


def shake(frames: Iterable[np.ndarray], *, fewest: int = 9) -> Shake:
    """Jitter over a run of full-size 8-bit luma frames from one shot (24 or so). A pan, a handheld sway, a dancer and footage at
    half the frame rate, which shows each picture twice, all pass."""
    last = before = None
    moves, textures = [], []
    for f in frames:
        if last is not None and shown_again(last, f):
            continue
        size, places = grid(*f.shape)
        now, texture = spectra(np.stack([f[y:y + size, x:x + size] for y, x in places]).astype(np.float32))
        textures.append(texture)
        if before is not None:
            moves.append(shifts(before, now, size))
        last, before = f, now
    if len(textures) < fewest:
        return Shake(0.0, 0.0, TOGETHER)
    texture = np.median(textures, axis=0)
    textured = texture >= LEAST_TEXTURE
    if not textured.any():
        return Shake(0.0, 0.0, TOGETHER)
    return common_step(np.array(moves)[:, textured], texture[textured])


def shakes(path: str, windows: Sequence[tuple[float, int]], *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe",
           jobs: int | None = None) -> list[Shake]:
    """The shake of each (start in seconds, frames) window of a file, in order of time and without overlap. Neighbouring windows
    are read in one pass: a seek for each of them decodes the same frames again and again."""
    info = media.probe(path, ffprobe=ffprobe)
    jobs = min(len(windows), jobs or max(1, min(8, (os.cpu_count() or 2) * 2 // 3)))
    if not jobs:
        return []
    edges = np.linspace(0, len(windows), jobs + 1).astype(int)

    def measure(part: Sequence[tuple[float, int]]) -> list[Shake]:
        return [shake(frames) for frames in media.gray_windows(path, info, part, ffmpeg=ffmpeg)]

    with ThreadPoolExecutor(jobs) as pool:
        return [s for found in pool.map(measure, [windows[a:b] for a, b in zip(edges, edges[1:])]) for s in found]
