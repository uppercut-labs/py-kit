"""Faults of a file's sound, on mono sample arrays."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import NamedTuple

import numpy as np

from ._fault import Fault


class MixOffset(NamedTuple):
    time: float      # where in the mix, in seconds
    late_ms: float   # how much later the file plays it
    match: float     # correlation, 0-1


def clicks(samples: np.ndarray, rate: int, *, ratio: float = 6.0, most: int = 50) -> list[float]:
    """Times of sample-to-sample jumps over `ratio` times the 99.9th percentile jump: a bad join, not a drum."""
    if len(samples) < rate:
        return []
    step = np.abs(np.diff(samples))
    usual = np.percentile(step, 99.9) or 1e-9
    found: list[float] = []
    last = -rate
    for i in np.flatnonzero(step > ratio * usual):
        if i - last > rate * 0.05:
            found.append(round(i / rate, 3))
        last = i
    return found[:most]


def level(samples: np.ndarray, rate: int, start: float, end: float) -> float:
    """RMS level in dBFS between two times; -120 when there is nothing there."""
    part = samples[max(0, int(start * rate)):int(end * rate)]
    return 10 * np.log10(float(np.mean(part.astype(np.float64) ** 2)) + 1e-12) if len(part) else -120.0


def missing_voice(samples: np.ndarray, rate: int, words: Iterable[tuple[float, float, str]], *, floor: float = -50.0,
                  longest_gap: float = 1.5) -> list[Fault]:
    """Spoken time without sound. `words` are (start, end, text) as they should be heard in this file."""
    spans: list[tuple[float, float, list[str]]] = []
    for start, end, text in words:
        if spans and start - spans[-1][1] < 0.3:
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]), [*spans[-1][2], text])
        else:
            spans.append((start, end, [text]))
    if not spans:
        return []
    loudest = max(level(samples, rate, a, b) for a, b, _ in spans)
    if loudest < floor:
        count = sum(len(text) for _, _, text in spans)
        return [Fault(spans[0][0], f"the voice is silent: {count} words should be heard and the loudest stretch is {loudest:.0f} dBFS")]
    faults = []
    for start, end, text in spans:
        t = start
        while t < end - longest_gap + 0.05:
            u = t
            while u < end and level(samples, rate, u, min(u + 0.1, end)) < floor:
                u += 0.1
            if u - t >= longest_gap - 1e-6:
                said = " ".join(" ".join(text).split()[:8])
                faults.append(Fault(round(t, 2), f"no voice at {t:.2f}-{u:.2f}s, where '{said}' should be heard"))
            t = max(u, t + 0.1)
    return faults


def mix_offsets(audio: np.ndarray, mix: np.ndarray, rate: int, *, windows: int = 5, length: float = 6.0,
                reach: float = 0.6) -> list[MixOffset]:
    """Where each of `windows` even stretches of the mix sits in the file's sound, by normalised correlation within
    `reach` seconds. Equal stream lengths do not show a middle that slipped; this does. Quiet stretches are left out."""
    n = min(len(audio), len(mix))
    size, pad = int(min(length, n / rate / 3) * rate), int(reach * rate)
    found = []
    for k in range(windows if size else 0):
        i = int((n - size) * k / max(1, windows - 1))
        x = mix[i:i + size].astype(np.float64)
        low = max(0, i - pad)
        y = audio[low:min(len(audio), i + size + pad)].astype(np.float64)
        energy_x = np.sqrt((x * x).sum())
        if energy_x < 1e-3 * np.sqrt(size):
            continue
        m = 1 << int(np.ceil(np.log2(len(x) + len(y))))
        c = np.fft.irfft(np.fft.rfft(y, m) * np.conj(np.fft.rfft(x, m)), m)[:len(y) - len(x) + 1]
        total = np.concatenate([[0.0], np.cumsum(y * y)])
        energy_y = np.sqrt(np.maximum(total[len(x):] - total[:-len(x)], 0))[:len(c)]
        c = c / (energy_x * np.maximum(energy_y, 1e-6 * energy_x) + 1e-12)
        j = int(np.argmax(c))
        found.append(MixOffset(round(i / rate, 2), round((low + j - i) / rate * 1000, 1), round(float(c[j]), 3)))
    return found


def mix_faults(offsets: Sequence[MixOffset], *, limit_ms: float = 40.0, weakest: float = 0.3) -> list[Fault]:
    faults = []
    for time, late, match in offsets:
        if match < weakest:
            faults.append(Fault(time, f"the audio near {time:.1f}s is not the mix (match {match:.2f})"))
        elif abs(late) > limit_ms:
            faults.append(Fault(time, f"the audio near {time:.1f}s is {abs(late):.0f} ms {'late' if late > 0 else 'early'} against the mix"))
    return faults


def sound_changes(old: np.ndarray, new: np.ndarray, rate: int, *, step: float = 0.1) -> list[tuple[float, float]]:
    """Stretches where two versions of a soundtrack differ: a residual over a quarter of the signal and over -50 dBFS.
    A second lossy encode of the same sound stays under both."""
    n = max(len(old), len(new))
    a, b = np.pad(old, (0, n - len(old))), np.pad(new, (0, n - len(new)))
    size = int(step * rate)
    found: list[tuple[float, float]] = []
    for i in range(0, n - size // 2, size):
        x, y = a[i:i + size], b[i:i + size]
        rest = np.sqrt(np.mean((x - y) ** 2))
        if rest > 0.00316 and rest > 0.25 * np.sqrt(max(np.mean(x ** 2), np.mean(y ** 2))):
            t = i / rate
            if found and t - found[-1][1] < 0.25:
                found[-1] = (found[-1][0], round(t + step, 3))
            else:
                found.append((round(t, 3), round(t + step, 3)))
    return found
