"""Frames, sound level and words around one moment, on one time axis.

A cut-off word, a click and a jump in the picture are each easy to miss in a
row of frames, a waveform or a transcript. Drawn over each other they show.
"""

from __future__ import annotations

import array
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Final, NamedTuple, Sequence

from PIL import Image, ImageDraw

from .sheet import load_font
from .video import ffmpeg_available, format_time, grab_frame, probe_duration, probe_fps

BAR: Final[float] = 0.005  # seconds: a 20 ms click is four bars wide
_RATE: Final[int] = 16000
_FLOOR_DB: Final[float] = -60.0
_WAVE_H, _WORDS_H, _TITLE_H = 160, 58, 26
_FRAMES: Final[int] = 10


class Word(NamedTuple):
    start: float
    end: float
    text: str


class Level(NamedTuple):
    """The sound level of the bar that starts at ``at``."""

    at: float
    db: float


def sound_levels(path: str | os.PathLike[str], start: float, end: float) -> list[Level]:
    """Level in dBFS of every 5 ms between two seconds of a file's first audio stream; empty when it has none."""
    if not ffmpeg_available():
        raise RuntimeError("ffmpeg was not found on PATH")
    start = max(start, 0.0)
    if end <= start:
        return []
    raw = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.4f}", "-t", f"{end - start:.4f}", "-i", str(path), "-vn", "-ac", "1",
         "-af", f"aresample={_RATE}:async=1:first_pts=0", "-f", "f32le", "-"],
        capture_output=True, check=False,
    ).stdout
    samples = array.array("f", raw[:len(raw) // 4 * 4])
    if sys.byteorder == "big":
        samples.byteswap()
    n = int(_RATE * BAR)
    out = []
    for k in range(len(samples) // n):
        block = samples[k * n:(k + 1) * n]
        out.append(Level(start + k * BAR, 20 * math.log10(math.sqrt(sum(v * v for v in block) / n) + 1e-9)))
    return out


def strip_times(at: float, fps: float, span: float = 1.5) -> list[float]:
    """The ten frame times of a strip: evenly spaced, except that the middle two are the frames on either side of ``at``."""
    step = 2 * span / _FRAMES
    times = [at - span + step * (k + 0.5) for k in range(_FRAMES)]
    # A seek lands on the first frame at or after its time, so each is asked for just before its own.
    times[4], times[5] = at - 1.1 / fps, at - 0.1 / fps
    return times


def draw_strip(
    frames: Sequence[Image.Image],
    levels: Sequence[Level],
    words: Sequence[Word],
    *,
    at: float,
    span: float = 1.5,
    voiced: Callable[[float], bool] | None = None,
    title: str = "",
    width: int = 1920,
) -> Image.Image:
    """Draw one strip from ``at - span`` to ``at + span`` with a red line at ``at``.

    ``voiced`` says whether a voice sounds at a second: those bars are green,
    the others gray.
    """
    if not frames:
        raise ValueError("a strip needs at least one frame")
    if span <= 0:
        raise ValueError("span must be positive")
    tile = width // len(frames)
    shots = [f.convert("RGB").resize((tile - 2, max(1, round(f.height * (tile - 2) / f.width)))) for f in frames]
    top = _TITLE_H + max(s.height for s in shots)
    bottom = top + _WAVE_H
    image = Image.new("RGB", (width, bottom + _WORDS_H), (18, 18, 18))
    draw = ImageDraw.Draw(image)
    small, normal = load_font(14), load_font(16)

    def x(t: float) -> float:
        return (t - at + span) / (2 * span) * width

    def y(db: float) -> float:
        return top + _WAVE_H * min(max(db / _FLOOR_DB, 0.0), 1.0)

    draw.text((8, 4), title or f"cut at {format_time(at)}", font=normal, fill=(255, 230, 0))
    for i, shot in enumerate(shots):
        image.paste(shot, (i * tile + 1, _TITLE_H))
    for level in levels:
        if at - span <= level.at < at + span:
            voice = voiced is not None and voiced(level.at)
            draw.rectangle((x(level.at), y(level.db), x(level.at + BAR), bottom), fill=(60, 200, 110) if voice else (130, 130, 130))
    for db in (-20, -40):
        draw.line((0, y(db), width, y(db)), fill=(80, 80, 80))
        draw.text((4, y(db) - 16), f"{db} dB", font=small, fill=(170, 170, 170))
    shown = [w for w in words if w.end > at - span and w.start < at + span]
    for n, word in enumerate(shown):
        row = bottom + 6 + 25 * (n % 2)  # two rows, so close words do not overlap
        draw.rectangle((x(word.start), row, max(x(word.end), x(word.start) + 1), row + 21), outline=(120, 170, 255), fill=(30, 45, 80))
        draw.text((max(x(word.start), 0) + 3, row + 2), word.text, font=normal, fill=(255, 255, 255))
    draw.line((width / 2, _TITLE_H, width / 2, bottom + _WORDS_H), fill=(255, 60, 60), width=3)
    return image


def video_strip(
    video: str | os.PathLike[str],
    at: float,
    words: Sequence[Word] = (),
    *,
    span: float = 1.5,
    voiced: Callable[[float], bool] | None = None,
    width: int = 1920,
) -> Image.Image:
    """The strip of a video around ``at`` seconds: ten frames, the level, and the words at their times."""
    path = str(video)
    fps, last = probe_fps(path), probe_duration(path)
    frames = [grab_frame(path, min(max(t, 0.0), last - 1 / fps), width // _FRAMES, step=1 / fps) for t in strip_times(at, fps, span)]
    return draw_strip(frames, sound_levels(path, at - span, at + span), words, at=at, span=span, voiced=voiced,
                      title=f"{Path(path).name}  cut at {format_time(at)}", width=width)


def stack(images: Sequence[Image.Image], gap: int = 8) -> Image.Image:
    """Images under each other on white, for several strips in one file."""
    if not images:
        raise ValueError("no images to stack")
    sheet = Image.new("RGB", (max(i.width for i in images), sum(i.height + gap for i in images)), "white")
    y = 0
    for image in images:
        sheet.paste(image, (0, y))
        y += image.height + gap
    return sheet
