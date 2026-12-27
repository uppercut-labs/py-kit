"""Recordings made for the tests: bursts of tone at known times, with quiet noise between them."""

from __future__ import annotations

import math
import random
import wave
from array import array
from collections.abc import Sequence
from pathlib import Path
from typing import Final

ROOM_DB: Final[float] = -65.0


def write_bursts(
    path: Path,
    bursts: Sequence[tuple[int, int]],
    duration_ms: int,
    *,
    rate: int = 16000,
    channels: int = 1,
    level: float = 0.3,
    room_db: float = ROOM_DB,
) -> Path:
    """A 16-bit WAV that is loud from the start to the end of each burst and nearly silent in between."""
    noise: random.Random = random.Random(7)
    room: float = 10 ** (room_db / 20) * math.sqrt(2)
    loud: list[bool] = [False] * (duration_ms * rate // 1000)
    for start, end in bursts:
        for index in range(start * rate // 1000, end * rate // 1000):
            loud[index] = True
    samples: array[int] = array("h")
    for index, on in enumerate(loud):
        value: float = level * math.sin(2 * math.pi * 220 * index / rate) if on else 0.0
        value = max(-1.0, min(1.0, value + noise.uniform(-room, room)))
        samples.extend([round(value * 32767)] * channels)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(samples.tobytes())
    return path
