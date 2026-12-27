"""Test sounds that can be told apart again in a finished mix: the voice is low, the bed is a high tone."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

RATE: Final[int] = 48_000
VOICE_HZ: Final[int] = 300
BED_HZ: Final[int] = 4000
EFFECT_HZ: Final[int] = 9000


def write(path: Path, samples: NDArray[np.float64], channels: int = 1) -> Path:
    """Samples as a sound file whose kind follows from its suffix."""
    source: list[str] = ["-f", "f32le", "-ar", str(RATE), "-ac", str(channels), "-i", "-"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *source, str(path)], input=samples.astype("<f4").tobytes(), check=True)
    return path


def tone(hertz: float, seconds: float, level: float = 0.2) -> NDArray[np.float64]:
    return level * np.sin(2 * np.pi * hertz * np.arange(round(seconds * RATE)) / RATE)


def speech(spans: Sequence[tuple[float, float]], seconds: float, level: float = 0.3) -> NDArray[np.float64]:
    """Syllables: four bursts a second inside every span, and faint room noise everywhere."""
    at: NDArray[np.float64] = np.arange(round(seconds * RATE)) / RATE
    syllables: NDArray[np.float64] = 0.55 + 0.45 * np.cos(2 * np.pi * 4 * at)
    speaking: NDArray[np.bool_] = np.zeros(len(at), np.bool_)
    for start, end in spans:
        speaking |= (at >= start) & (at < end)
    voice: NDArray[np.float64] = level * syllables * np.sin(2 * np.pi * VOICE_HZ * at) * speaking
    return voice + np.random.default_rng(1).normal(0, 0.0005, len(at))


def decode(path: Path, *filters: str) -> NDArray[np.float32]:
    """The left side of a file, decoded."""
    done: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-af", ",".join([*filters, "pan=mono|c0=c0"]), "-ar", str(RATE), "-f", "f32le", "-"],
        capture_output=True, check=True,
    )  # fmt: skip
    return np.frombuffer(done.stdout, "<f4").astype(np.float32)


class Levels:
    """How loud one pitch is in a file over time, in dB, whatever else is playing."""

    def __init__(self, path: Path, hertz: int) -> None:
        narrow: str = f"bandpass=f={hertz}:width_type=h:w={hertz // 6}"
        self._samples: Final[NDArray[np.float32]] = decode(path, narrow, narrow)

    def at(self, start: float, end: float) -> float:
        part: NDArray[np.float32] = self._samples[round(start * RATE) : round(end * RATE)]
        return float(20 * np.log10(np.sqrt(np.mean(part.astype(np.float64) ** 2)) + 1e-9))
