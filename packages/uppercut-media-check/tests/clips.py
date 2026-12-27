"""Real clips, made with ffmpeg for each test."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

SIZE: Final[str] = "320x180"
# On the frames, because newer ffmpeg versions pass over the options of the same name when the frames say nothing.
BT709: Final[str] = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"
H264: Final[tuple[str, ...]] = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
AAC: Final[tuple[str, ...]] = ("-c:a", "aac", "-b:a", "128k")
WEBM: Final[tuple[str, ...]] = ("-s", "160x90", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus")
MOVING: Final[str] = f"testsrc2=s={SIZE}:r=30:d=4"
TONE: Final[str] = "sine=440:r=48000:d=4"


def ffmpeg(*arguments: str | Path) -> None:
    """Run ffmpeg and fail the test when it does."""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, arguments)], check=True)


def clip(path: Path, *options: str, picture: str = MOVING, sound: str | None = TONE) -> Path:
    """A clip with a picture and, unless it is None, a sound. Options go last, before the file name."""
    inputs: list[str] = ["-f", "lavfi", "-i", picture]
    encoders: list[str] = ["-vf", BT709, *H264]
    if sound is not None:
        inputs += ["-f", "lavfi", "-i", sound]
        encoders += AAC
    ffmpeg(*inputs, *encoders, *options, path)
    return path


def plain_decode_exit(path: Path) -> int:
    """The exit code of the check that people write by hand."""
    done: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, check=False
    )
    return done.returncode


def cut(path: Path, share: float) -> Path:
    """The first part of a file, as an interrupted copy leaves it."""
    data: bytes = path.read_bytes()
    out: Path = path.with_name(f"cut-{share}-{path.name}")
    out.write_bytes(data[: int(len(data) * share)])
    return out
