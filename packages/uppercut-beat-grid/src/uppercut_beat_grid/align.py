"""Check and fix cut times against a beat grid."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from .grid import beat_times, with_half_beats


@dataclass(frozen=True)
class CutResult:
    cut: float
    nearest: float
    delta_ms: float  # cut minus nearest beat
    residual_ms: float  # delta after the global offset is removed
    ok: bool


@dataclass(frozen=True)
class AlignReport:
    results: list[CutResult]
    offset_ms: float
    tolerance_ms: float

    @property
    def misses(self) -> int:
        return sum(not r.ok for r in self.results)

    @property
    def all_ok(self) -> bool:
        return self.misses == 0


def cut_times(cuts: Sequence[Any] | Mapping[str, Any]) -> list[float]:
    """Cut times from a list of numbers or `{"t": ...}` dicts, or a dict with a `cuts` list."""
    items = cuts["cuts"] if isinstance(cuts, Mapping) else cuts
    return [float(c["t"]) if isinstance(c, Mapping) else float(c) for c in items]


def align(
    cuts: Sequence[Any] | Mapping[str, Any],
    beats: Sequence[Any] | Mapping[str, Any],
    tolerance_ms: float = 17.0,
    half: bool = False,
    auto_offset: bool = False,
) -> AlignReport:
    """Measure how far each cut is from the nearest beat.

    `tolerance_ms` is how far a cut may sit from a beat and still pass: 17 ms is one frame at
    60 fps, 34 ms one frame at 30 fps. With `half`, half-beats count as targets too. With
    `auto_offset`, the median cut-to-beat delta is removed first, for checking a delivered
    file whose detected beats lag the true transients by a constant.
    """
    if tolerance_ms < 0:
        raise ValueError("tolerance_ms must not be negative")
    cs = cut_times(cuts)
    bs = beat_times(beats)
    if not bs:
        raise ValueError("there are no beats to align to")
    if half:
        bs = with_half_beats(bs)
    arr = np.asarray(bs)
    nearest = [float(arr[int(np.argmin(np.abs(arr - c)))]) for c in cs]
    deltas = [(c - n) * 1000.0 for c, n in zip(cs, nearest)]
    offset = float(np.median(deltas)) if auto_offset and deltas else 0.0
    results = [
        CutResult(c, n, d, d - offset, abs(d - offset) <= tolerance_ms) for c, n, d in zip(cs, nearest, deltas)
    ]
    return AlignReport(results, offset, tolerance_ms)


def snap_cuts(
    cuts: Sequence[Any] | Mapping[str, Any],
    beats: Sequence[Any] | Mapping[str, Any],
    half: bool = False,
    reach: float | None = None,
) -> list[float]:
    """Move each cut to its nearest beat. Cuts farther than `reach` seconds from any beat are kept."""
    cs = cut_times(cuts)
    bs = beat_times(beats)
    if not bs:
        raise ValueError("there are no beats to snap to")
    if half:
        bs = with_half_beats(bs)
    arr = np.asarray(bs)
    out = []
    for c in cs:
        nearest = float(arr[int(np.argmin(np.abs(arr - c)))])
        out.append(nearest if reach is None or abs(nearest - c) <= reach else c)
    return out


@dataclass(frozen=True)
class ChanceReport:
    scored: int  # cuts inside the grid
    hits: int  # of those, within tolerance
    mean_slid: float  # mean hits of the same cut list slid against the grid
    percentile: float  # where the real list sits among the slid copies

    @property
    def above_chance(self) -> bool:
        return self.percentile >= 95


def chance(
    cuts: Sequence[Any] | Mapping[str, Any],
    beats: Sequence[Any] | Mapping[str, Any],
    tolerance_ms: float = 17.0,
    half: bool = False,
    search_offset: bool = False,
    trials: int = 2000,
) -> ChanceReport:
    """How often the same cut list, slid against the grid, lands as well.

    Sliding keeps the edit's own spacing, so only its relation to the music changes. A hit rate
    alone says little: a window of +-34 ms on a half-beat grid at 100 BPM covers 23 % of the time.
    `search_offset` gives every list its best constant offset, for a measured reference whose
    beats lag by an unknown constant.
    """
    bs = beat_times(beats)
    if half:
        bs = with_half_beats(bs)
    grid = np.sort(np.asarray(bs, dtype=float))
    if len(grid) < 2:
        return ChanceReport(0, 0, 0.0, 0.0)
    period = float(np.median(np.diff(grid)))
    cs = np.array([c for c in cut_times(cuts) if grid[0] - period <= c <= grid[-1] + period])
    if not len(cs):
        return ChanceReport(0, 0, 0.0, 0.0)
    low, span = grid[0], grid[-1] - grid[0] + period
    offsets = np.linspace(-period / 2, period / 2, 41) if search_offset else [0.0]
    tolerance = tolerance_ms / 1000.0

    def score(c: np.ndarray) -> np.ndarray:
        best = np.zeros(c.shape[:-1], dtype=int)
        for offset in offsets:
            x = c + offset
            i = np.clip(np.searchsorted(grid, x), 1, len(grid) - 1)
            best = np.maximum(best, (np.minimum(np.abs(x - grid[i - 1]), np.abs(x - grid[i])) <= tolerance).sum(-1))
        return best

    real = int(score(cs))
    shifts = np.random.default_rng(7).uniform(0, span, (trials, 1))
    slid = score((cs[None, :] - low + shifts) % span + low)
    percentile = 100.0 * float((slid < real).mean() + 0.5 * (slid == real).mean())
    return ChanceReport(len(cs), real, float(slid.mean()), percentile)


def variety(cuts: Sequence[Any] | Mapping[str, Any]) -> tuple[float, int]:
    """Coefficient of variation of the shot lengths between cuts (0: every shot the same length),
    and the number of shots measured."""
    lengths = np.diff(sorted(cut_times(cuts)))
    cv = float(lengths.std() / lengths.mean()) if len(lengths) and lengths.mean() else 0.0
    return cv, len(lengths)
