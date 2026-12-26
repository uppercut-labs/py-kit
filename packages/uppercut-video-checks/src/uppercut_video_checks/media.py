"""Decode a file into the arrays the checks take. ffmpeg and ffprobe come from PATH unless a caller names them."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np
from uppercut_subprocess_runner import kill_tree, popen_group, run


class DecodeError(RuntimeError):
    """ffmpeg or ffprobe could not read the file."""


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: float
    duration: float


def probe(path: str, *, ffprobe: str = "ffprobe", timeout: float = 60) -> VideoInfo:
    result = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                  "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(path)], timeout=timeout)
    if not result.ok:
        raise DecodeError(f"{path}: {result.error_tail(400).strip() or result.stop_reason}")
    data = json.loads(result.stdout_text)
    if not data.get("streams"):
        raise DecodeError(f"{path}: no video stream")
    stream = data["streams"][0]
    top, bottom = stream["r_frame_rate"].split("/")
    return VideoInfo(int(stream["width"]), int(stream["height"]), float(top) / float(bottom),
                     float(data.get("format", {}).get("duration") or 0.0))


def raw_frames(args: Sequence[str], shape: tuple[int, ...], *, ffmpeg: str = "ffmpeg") -> Iterator[np.ndarray]:
    """uint8 arrays of `shape` from an ffmpeg command that writes raw video. `args` is everything between the program and
    the output: inputs, filters and -pix_fmt. The process tree is stopped when the caller stops reading."""
    command = [ffmpeg, "-nostdin", "-v", "error", *args, "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    size = int(np.prod(shape))
    process = popen_group(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        while len(data := process.stdout.read(size)) == size:
            yield np.frombuffer(data, np.uint8).reshape(shape)
        process.wait()
    finally:
        process.stdout.close()
        if process.poll() is None:
            kill_tree(process, grace=1.0)


def yuv_frames(path: str, width: int, height: int, *, fps: float | None = None, ffmpeg: str = "ffmpeg") -> Iterator[np.ndarray]:
    """Every frame as float32 YUV 4:4:4 planes (3, height, width), 0-1. `fps` resamples; None keeps the file's frames."""
    rate = f"fps={fps}," if fps else ""
    args = ["-i", str(path), "-an", "-vf", f"{rate}scale={width}:{height}:flags=area,format=yuv444p"]
    for frame in raw_frames(args, (3, height, width), ffmpeg=ffmpeg):
        yield frame.astype(np.float32) / 255.0


def gray_frames(path: str, width: int, height: int, *, start: float = 0.0, count: int | None = None, select: str = "",
                ffmpeg: str = "ffmpeg") -> Iterator[np.ndarray]:
    """Full-size luma frames from `start` seconds. `select` is an ffmpeg select expression."""
    args = [*(["-ss", f"{max(start, 0):.4f}"] if start else []), "-i", str(path), "-an",
            *(["-frames:v", str(count)] if count else []),
            "-vf", (f"select='{select}'," if select else "") + "format=gray"]
    return raw_frames(args, (height, width), ffmpeg=ffmpeg)


def samples(path: str, rate: int = 48000, *, ffmpeg: str = "ffmpeg", timeout: float = 600) -> np.ndarray:
    """The file's sound as mono float32. An empty array when it has none."""
    result = run([ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"],
                 timeout=timeout, max_output=None)
    return np.frombuffer(result.stdout, np.float32)
