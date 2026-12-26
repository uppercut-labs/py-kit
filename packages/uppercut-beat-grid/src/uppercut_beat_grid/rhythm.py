"""Weigh the audible hits of a track, and choose cut points from them."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

import numpy as np

HIT_WEIGHTS = {"return": 1.6, "section": 2.0, "phrase": 0.9, "clap": 1.0, "kick": 0.8, "bass": 0.7, "hat": 0.2}
DRUMS = ("kick", "clap", "bass")


def metric_weight(t: float, downbeat: float, period: float, beats_per_bar: int = 4) -> float:
    """1.0 on the downbeat, 0.8 on the half bar, 0.6 on other beats, 0.4 on eighths, 0.25 on
    sixteenths, else 0.15."""
    position = ((t - downbeat) % (beats_per_bar * period)) / period
    for grid, weight in ((beats_per_bar, 1.0), (beats_per_bar / 2, 0.8), (1, 0.6), (0.5, 0.4), (0.25, 0.25)):
        if min(position % grid, grid - position % grid) < 0.09:
            return weight
    return 0.15


def weigh_hits(
    raw: Iterable[tuple[str, float, float]],
    downbeat: float,
    period: float,
    beats_per_bar: int = 4,
    weights: Mapping[str, float] = HIT_WEIGHTS,
) -> list[dict[str, Any]]:
    """One weighted event per audible hit.

    `raw` is `(kind, time, strength 0..1)` from any sources (drum and bass onsets, section
    starts, sung phrases). Sources within 45 ms merge into one event, which sits on its strongest
    drum transient. The weight says how much a cut there means: the kind's weight scaled by
    strength and by where it falls in the bar. Returns `[{t, w, kinds, beat_pos}]`.
    """
    events: list[dict[str, Any]] = []
    for kind, t, strength in sorted(raw, key=lambda r: r[1]):
        w = weights[kind] * (0.5 + 0.5 * min(strength, 1.0))
        drum = kind in DRUMS
        if events and t - events[-1]["anchor"] < 0.045:
            e = events[-1]
            e["w"] += 0.3 * w if kind in e["kinds"] else w
            e["kinds"].append(kind)
            if drum and w > e["best"]:
                e["t"], e["best"] = t, w
        else:
            events.append({"t": t, "anchor": t, "best": w if drum else 0.0, "kinds": [kind], "w": w})
    return [
        {
            "t": round(float(e["t"]), 3),
            "w": round(float(e["w"] * (0.55 + 0.45 * metric_weight(e["t"], downbeat, period, beats_per_bar))), 3),
            "kinds": sorted(set(e["kinds"])),
            "beat_pos": round(float(((e["t"] - downbeat) % (beats_per_bar * period)) / period), 2),
        }
        for e in events
    ]


def plan_cuts(
    hits: Sequence[Mapping[str, Any]],
    start: float,
    end: float,
    shortest: float = 0.8,
    target: float = 1.7,
    longest: float = 3.45,
    floor: float = 0.6,
    fps: float = 60.0,
    seed: int = 0,
) -> list[dict[str, Any]]:
    """Cut points between `start` and `end` chosen from weighted hits.

    Each cut earns its hit's weight, pays for a shot outside `shortest..longest` or far from
    `target`, and pays for repeating the length of either of the two shots before it, so the
    rhythm stays on the music without turning mechanical. A cut lands on the frame that contains
    its hit. Hits weighing less than `floor` are not used. Returns `[{t, on, w}]`, the same list
    for the same arguments.
    """
    if not 0 < shortest <= target <= longest:
        raise ValueError("need 0 < shortest <= target <= longest")
    if fps <= 0:
        raise ValueError("fps must be positive")
    if end - start < 2 * shortest:
        return []
    points = [{"t": start, "w": 0.0, "kinds": []}]
    points += [h for h in hits if start + shortest - 0.01 <= h["t"] <= end - shortest + 0.01 and h["w"] >= floor]
    points.append({"t": end, "w": 0.0, "kinds": []})
    n = len(points)
    rng = np.random.default_rng(seed)
    gain = [p["w"] * (1 + 0.15 * rng.standard_normal()) for p in points]

    def cost(length: float) -> float:
        out = 0.0
        if not shortest <= length <= longest:
            out = 8.0 * (min(abs(length - shortest), abs(length - longest)) / shortest) ** 2 + 2.0
        return out + 0.35 * abs(np.log(length / target))

    best: dict[tuple[int, int], float] = {}  # the best sequence whose last shot is points[i] to points[j]
    back: dict[tuple[int, int], int] = {}
    for j in range(1, n):
        length = points[j]["t"] - start
        if j == 1 or length <= longest * 1.4:
            best[(0, j)] = gain[j] - cost(length)
    for j in range(1, n):
        for i in range(j):
            if (i, j) not in best:
                continue
            last = points[j]["t"] - points[i]["t"]
            h = back.get((i, j))
            before = points[i]["t"] - points[h]["t"] if h is not None else None
            for k in range(j + 1, n):
                length = points[k]["t"] - points[j]["t"]
                if length > longest * 1.4 and k > j + 1:  # the next hit is always reachable
                    break
                if length < shortest * 0.8 and k < n - 1:
                    continue
                score = best[(i, j)] + gain[k] - cost(length)
                score -= 0.9 if abs(length - last) < 0.035 else 0.0
                score -= 0.5 if before is not None and abs(length - before) < 0.035 else 0.0
                if score > best.get((j, k), -1e18):
                    best[(j, k)], back[(j, k)] = score, i
    i, j = max((ij for ij in best if ij[1] == n - 1), key=lambda ij: best[ij])
    chain = [j, i]
    while (i, j) in back:
        i, j = back[(i, j)], i
        chain.append(i)
    return [
        {
            "t": round(float(np.floor(points[c]["t"] * fps + 1e-6) / fps), 4),
            "on": "+".join(points[c]["kinds"]),
            "w": points[c]["w"],
        }
        for c in chain[::-1][1:-1]
    ]
