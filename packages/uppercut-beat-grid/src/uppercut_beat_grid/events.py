"""Is there a sound on each picture event? Measured on the audio, not read from a cue list."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

STEP = 0.005
FLOOR_POWER = 1e-6  # -60 dBFS: a hit out of silence does not read as an endless rise


@dataclass(frozen=True)
class EventResult:
    id: str
    t: float
    at: str  # "onset" or "peak"
    ok: bool
    db: float | None  # the measured rise or prominence at the event
    found_t: float | None  # where it was found; when not ok, the nearest rise within 3 s


def read_events(data: Sequence[Any] | Mapping[str, Any]) -> list[dict[str, Any]]:
    """Events from a list, or a dict with an `events` or `cues` list.

    Each entry has `t` (or `start` plus `sfx_offset`, default -0.05). `at` is "onset" (a rise
    at that time) or "peak" (the loudest moment around it); an entry that names a sound file
    (`file` or `sfx`) is a sound cue and defaults to its peak. Entries without a time are skipped.
    """
    items = data.get("events") or data.get("cues") or [] if isinstance(data, Mapping) else data
    out = []
    for i, e in enumerate(items):
        if "t" not in e and not e.get("sfx"):
            continue
        t = e["t"] if "t" in e else e["start"] + e.get("sfx_offset", -0.05)
        sound = "file" in e or "sfx" in e
        at = e.get("at") or e.get("align") or e.get("sfx_align") or ("peak" if sound else "onset")
        out.append({**e, "t": float(t), "at": "peak" if at == "peak" else "onset",
                    "id": str(e.get("id") or e.get("sfx") or f"event {i + 1}")})
    return out


def check_events(
    y: np.ndarray,
    sr: int,
    events: Sequence[Mapping[str, Any]],
    tolerance: float = 0.034,
    min_rise_db: float = 6.0,
) -> list[EventResult]:
    """For each event (from `read_events`), the measured sound at its time.

    "onset": a rise of at least `min_rise_db` over the 100 ms before, within `tolerance` seconds.
    "peak": the centre of the loudest 20 ms within 250 ms of the event sits within `tolerance`
    of it, and that far over the median of the half second around. An event may carry its own `tolerance` and `min_db`.
    """
    y = np.asarray(y, dtype=np.float64)
    if y.ndim > 1:
        y = y.mean(axis=1)
    hop = max(1, int(round(STEP * sr)))
    n = len(y) // hop
    power = (y[: n * hop].reshape(n, hop) ** 2).mean(axis=1) if n else np.zeros(0)
    cumulative = np.concatenate([[0.0], np.cumsum(power)])
    step = hop / sr

    def db(low: int, high: int) -> float:
        low, high = max(0, low), min(n, high)
        mean = (cumulative[high] - cumulative[low]) / max(1, high - low)
        return 10 * math.log10(mean + FLOOR_POWER)

    def rise(i: int) -> float:
        return db(i, i + 2) - (db(i - 20, i) if i else 10 * math.log10(FLOOR_POWER))

    def body(i: int) -> float:
        return db(i - 2, i + 2)

    def onsets(window: range, need: float) -> list[int]:
        """The sharpest frame of each rise of `need` dB or more (runs under 50 ms apart are one)."""
        found: list[list[int]] = []
        for i in window:
            if rise(i) < need:
                continue
            if found and i - found[-1][-1] <= 10:
                found[-1].append(i)
            else:
                found.append([i])
        return [max(run, key=rise) for run in found]

    def around(t: float, half: float) -> range:
        return range(max(0, int(math.ceil((t - half) / step - 1e-6))), min(n, int((t + half) / step + 1e-6) + 1))

    out = []
    for e in events:
        t, tol, need = float(e["t"]), e.get("tolerance", tolerance), e.get("min_db", min_rise_db)
        ok, level, found = False, None, None
        if len(around(t, 0.25)):
            if e.get("at") == "peak":
                j = max(around(t, 0.25), key=body)
                levels = sorted(body(i) for i in around(t, 0.5))
                level = body(j) - levels[len(levels) // 2]
                ok, found = abs(j * step - t) <= tol + STEP and level >= need, j * step
            else:
                near = around(t, tol)
                j = max(near, key=rise) if len(near) else None
                level = None if j is None else rise(j)
                if j is not None and level >= need:
                    ok, found = True, j * step
                else:
                    others = onsets(around(t, 3.0), need)
                    if others:
                        found = min(others, key=lambda i: abs(i * step - t)) * step
        out.append(EventResult(str(e.get("id", "")), round(t, 3), str(e.get("at", "onset")), ok,
                               None if level is None else round(float(level), 1),
                               None if found is None else round(float(found), 3)))
    return out
