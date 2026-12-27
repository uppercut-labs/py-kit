"""Where a song's beat grid changes: a slowed intro or outro, an inserted beat, a second tempo.

Candidate grids are read from short windows across the song. Each is scored by the onsets on its beats
over time, and the best path through them, with a price for every change, gives the sections.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

SWITCH_COST = 15.0  # what a change of grid must earn back, in seconds of average onset level
OTHER_TEMPO = 0.92  # weight of a grid at another tempo: several fit any groove a little
RATIOS = np.exp(np.arange(np.log(0.7), np.log(1.43), 0.0015))  # periods tried, against the song's own
METRES = (3 / 4, 4 / 3)  # the same music counted in another metre, not a new tempo
WINDOW, TICK = 10.0, 0.1

Span = tuple[float, float, float, float]  # start, end, period, phase


def _level(env: np.ndarray, hs: float) -> np.ndarray:
    """Onset strength within 10 ms over the average of the 8 s around it: a quiet intro counts like a loud chorus."""
    reach = int(round(0.010 / hs))
    padded = np.pad(env, reach)
    peak = np.lib.stride_tricks.sliding_window_view(padded, 2 * reach + 1).max(axis=1)
    total = np.concatenate([[0.0], np.cumsum(peak)])
    at, half = np.arange(len(peak)), int(4 / hs)
    low, high = np.maximum(at - half, 0), np.minimum(at + half, len(peak))
    average = (total[high] - total[low]) / (high - low)
    return np.minimum(peak / np.maximum(average, 0.15 * peak.mean() + 1e-9), 8.0)


def _refine(env: np.ndarray, hs: float, start: float, end: float, period: float, phase: float) -> tuple[float, float]:
    """Period and phase by least squares on the onset peak nearest each beat of a stretch."""
    for reach_s in (0.03, 0.02):
        k = np.arange(np.ceil((start - phase) / period), np.floor((min(end, len(env) * hs - 0.05) - phase) / period) + 1)
        if len(k) < 8:
            break
        reach = int(round(reach_s / hs))
        idx = np.clip(np.round((phase + k * period) / hs).astype(int)[:, None] + np.arange(-reach, reach + 1), 0, len(env) - 1)
        peak = idx[np.arange(len(k)), np.argmax(env[idx], axis=1)]
        strength = env[peak]
        keep = strength >= np.median(strength)
        w = np.sqrt(strength[keep])
        (p0, p1), *_ = np.linalg.lstsq(np.stack([np.ones(keep.sum()), k[keep]], 1) * w[:, None], peak[keep] * hs * w, rcond=None)
        if abs(p1 / period - 1) > 0.006:  # refinement only nudges
            break
        period, phase = float(p1), float(p0)
    return period, phase % period


def _other_metre(ratio: float) -> bool:
    return any(abs(ratio / m - 1) < 0.0025 for m in METRES)


def _candidates(level: np.ndarray, hs: float, period: float, start: float, end: float, most: int = 4) -> list[tuple[float, float]]:
    """The grids that fit one window best, the song's own tempo always among them."""
    window, step = level[int(start / hs) : int(end / hs)][::2], hs * 2
    last, found = len(window) - 1, []
    for p in (period, *(period * RATIOS)):
        k, phases = np.arange(int(len(window) * step / p)), np.arange(0, p, 0.008)
        scores = window[np.minimum(np.round((phases[:, None] + k * p) / step).astype(np.int32), last)].mean(axis=1)
        best = int(np.argmax(scores))
        found.append((float(scores[best]), float(p), start + float(phases[best])))
    keep = [found[0]]
    for score, p, phase in sorted(found[1:], reverse=True):
        if len(keep) > most:
            break
        if not _other_metre(p / period) and all(abs(p / q[1] - 1) > 0.01 for q in keep):
            keep.append((score, p, phase))
    return [(p, phase) for _, p, phase in keep]


def _over_time(level: np.ndarray, hs: float, period: float, phase: float, ticks: np.ndarray) -> np.ndarray:
    """The onset level of the beat nearest each tick."""
    beats = phase + np.arange(int((len(level) * hs - phase) / period) + 1) * period
    on_beat = level[np.clip(np.round(beats / hs).astype(int), 0, len(level) - 1)]
    return on_beat[np.clip(np.round((ticks - phase) / period).astype(int), 0, len(on_beat) - 1)]


def _best_path(gain: np.ndarray, cost: float) -> list[int]:
    ticks, grids = gain.shape
    total, came, stay = gain[0].copy(), np.zeros((ticks, grids), np.int32), np.arange(grids)
    for i in range(1, ticks):
        best = int(np.argmax(total))
        came[i] = np.where(total >= total[best] - cost, stay, best)
        total = np.maximum(total, total[best] - cost) + gain[i]
    path = [int(np.argmax(total))]
    for i in range(ticks - 1, 0, -1):
        path.append(int(came[i, path[-1]]))
    return path[::-1]


def _mean_level(level: np.ndarray, hs: float, start: float, end: float, period: float, phase: float) -> float:
    beats = phase + np.arange(np.ceil((start - phase) / period), np.floor((end - phase) / period) + 1) * period
    return float(level[np.clip(np.round(beats / hs).astype(int), 0, len(level) - 1)].mean()) if len(beats) else 0.0


def _joined(env: np.ndarray, level: np.ndarray, hs: float, spans: list[Span], shortest: float) -> list[Span]:
    """Give a scrap to its better neighbour, and join neighbours that one grid explains as well as two."""
    spans = list(spans)
    while len(spans) > 1:
        i = min(range(len(spans)), key=lambda n: spans[n][1] - spans[n][0])
        start, end = spans[i][:2]
        if end - start >= shortest:
            break
        near = [n for n in (i - 1, i + 1) if 0 <= n < len(spans)]
        n = max(near, key=lambda n: _mean_level(level, hs, start, end, *spans[n][2:]))
        spans[n] = (min(spans[n][0], start), max(spans[n][1], end), *spans[n][2:])
        del spans[i]
    out = spans[:1]
    for b in spans[1:]:
        a = out[-1]
        if abs(a[2] / b[2] - 1) < 0.004:
            long_a, long_b, ends = a[1] - a[0], b[1] - b[0], (a[0], b[1])
            two = (_mean_level(level, hs, *a) * long_a + _mean_level(level, hs, *b) * long_b) / (long_a + long_b)
            one = max((_refine(env, hs, *ends, *g[2:]) for g in (a, b)), key=lambda g: _mean_level(level, hs, *ends, *g))
            if _mean_level(level, hs, *ends, *one) >= 0.95 * two:
                out[-1] = (*ends, *one)
                continue
        out.append(b)
    return out


def tempo_sections(env: np.ndarray, hop_seconds: float, fit: Mapping[str, Any], shortest: float = 5.0) -> list[dict[str, float]]:
    """Split a song where its beat grid changes. `env` is an onset envelope and `fit` its `fit_tempo` result.

    Returns one dict per section, in order and without gaps: `{start, end, bpm, period, phase, speed}`. Beat k of a
    section falls at `phase + k * period`; `speed` is its tempo over the longest section's, so a part slowed to
    0.8 of the song reads 0.8. A steady song returns one section. Tempos from 0.7 to 1.43 of the fitted one are
    searched; a section at the same tempo means the beat jumped, by an inserted beat or an edit.
    """
    env, hs = np.asarray(env, dtype=np.float64), hop_seconds
    length, period = len(env) * hs, float(fit["period"])
    whole = (period, float(fit["phase"]))
    spans: list[Span] = [(0.0, length, *whole)]
    if length >= 2 * WINDOW:
        level = _level(env, hs)
        grids = [whole]
        for start in np.arange(0, length - WINDOW, max(WINDOW / 2, length / 120)):  # an hour of audio stays at 120 windows
            stretch = (float(start), float(start) + WINDOW)
            grids += [_refine(env, hs, *stretch, *g) for g in _candidates(level, hs, period, *stretch)]
        ticks = (np.arange(int(length / TICK)) + 0.5) * TICK
        for _ in range(3):  # each round scores the grids refitted on the sections the last one found
            grids = [whole] + [g for g in grids[1:] if not _other_metre(g[0] / period)]
            weight = [1.0 if abs(p / period - 1) < 0.004 else OTHER_TEMPO for p, _ in grids]
            gain = np.stack([_over_time(level, hs, *g, ticks) * w * TICK for g, w in zip(grids, weight)], 1)
            path = _best_path(gain, SWITCH_COST)
            cuts = [0, *(i for i in range(1, len(path)) if path[i] != path[i - 1]), len(path)]
            spans = [(a * TICK, b * TICK if b < len(path) else length, *grids[path[a]]) for a, b in zip(cuts, cuts[1:])]
            grids = [whole] + [g for s in spans for g in (s[2:], _refine(env, hs, *s))]
        spans = _joined(env, level, hs, spans, shortest)
    main = max(spans, key=lambda s: s[1] - s[0])[2]
    if len(spans) == 1:
        spans = [(0.0, length, *whole)]
        main = period
    return [{"start": round(a, 2), "end": round(b, 2), "bpm": round(60 / p, 3), "period": round(p, 6),
             "phase": round(a + (ph - a) % p, 4), "speed": round(main / p, 4)} for a, b, p, ph in spans]
