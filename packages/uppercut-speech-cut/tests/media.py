"""Recordings whose every frame and sample can be told apart, and readers that say which ones came out.

A frame shows its own number, one more than its index, as sixteen black or white blocks. A black frame reads as 0.
"""

from __future__ import annotations

import json
import math
import random
import subprocess
from array import array
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Final

from uppercut_transcript import Word

RATE: Final[int] = 48000
BLOCK: Final[int] = 16
WIDTH: Final[int] = BLOCK * 16
HEIGHT: Final[int] = 32


def run(*command: str, data: bytes | None = None) -> bytes:
    return subprocess.run(command, check=True, capture_output=True, input=data).stdout


def write_talk(path: Path, bursts: Sequence[tuple[int, int]], duration_ms: int, *, room_db: float = -70.0) -> Path:
    """Sound that is loud during the bursts and nearly silent between them. Every burst has its own noise."""
    noise: random.Random = random.Random(3)
    room: float = 10 ** (room_db / 20)
    samples: array[float] = array("f", (noise.uniform(-room, room) for _ in range(duration_ms * RATE // 1000)))
    for start, end in bursts:
        for index in range(start * RATE // 1000, end * RATE // 1000):
            samples[index] += 0.25 * math.sin(index / 20) + noise.uniform(-0.1, 0.1)
    run(*f"ffmpeg -v error -y -f f32le -ar {RATE} -ac 1 -i - -c:a pcm_s24le".split(), str(path), data=samples.tobytes())
    return path


def write_video(path: Path, frames: int, fps: Fraction, sound: Path | None = None, *extra: str) -> Path:
    """A video of numbered frames, with a sound file under it."""
    picture: bytes = b"".join(_numbered(number) for number in range(1, frames + 1))
    command: list[str] = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray"]
    command += ["-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "-"]
    command += [] if sound is None else ["-i", str(sound), "-c:a", "aac", "-b:a", "192k"]
    run(*command, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", *extra, str(path), data=picture)
    return path


def frame_numbers(path: Path) -> list[int]:
    """The number on every frame of a video."""
    raw: bytes = run(
        "ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-"
    )
    size: int = WIDTH * HEIGHT
    row: int = WIDTH * (HEIGHT // 2)
    return [
        sum(1 << block for block in range(16) if raw[at + row + block * BLOCK + BLOCK // 2] > 128)
        for at in range(0, len(raw), size)
    ]


def frame_times(path: Path) -> list[Fraction]:
    """When every frame of a video is shown, in seconds, exactly as the file says."""
    command: str = "ffprobe -v error -select_streams v:0 -show_entries stream=time_base:frame=pts -of json"
    answer: dict[str, list[dict[str, str]]] = json.loads(run(*command.split(), str(path)))
    base: Fraction = Fraction(answer["streams"][0]["time_base"])
    return [int(frame["pts"]) * base for frame in answer["frames"]]


def samples_of(path: Path) -> array[float]:
    """The sound of a file, decoded."""
    return array("f", run("ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-"))


def words_at(text: str, bursts: Sequence[tuple[int, int]], *, off_ms: int = 0) -> list[Word]:
    """One word for each burst, with times that are off the way a recogniser's are."""
    spoken: list[str] = text.split()
    assert len(spoken) == len(bursts)
    return [
        Word(word, max(0, start - off_ms), end + off_ms // 2) for word, (start, end) in zip(spoken, bursts, strict=True)
    ]


def _numbered(number: int) -> bytes:
    row: bytes = b"".join((b"\xff" if number >> block & 1 else b"\x00") * BLOCK for block in range(16))
    return row * HEIGHT
