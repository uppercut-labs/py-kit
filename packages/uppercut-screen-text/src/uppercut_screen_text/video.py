"""Every frame of a video as gray, each with its own time, so a variable-rate screen recording keeps what it has."""
from __future__ import annotations

import json
import subprocess
import tempfile
from typing import Iterator, List, NamedTuple

import numpy as np


class Video(NamedTuple):
    width: int  # as displayed, after rotation
    height: int
    times: List[float]  # one per frame, from 0
    frame_length: float

    @property
    def duration(self) -> float:
        return self.times[-1] + self.frame_length


def probe(path, ffprobe: str = "ffprobe") -> Video:
    """Raises ValueError when the file holds no video."""
    p = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation:packet=pts_time", "-of", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        data = json.loads(p.stdout)
        stream = data["streams"][0]
        width, height = stream["width"], stream["height"]
    except (ValueError, KeyError, IndexError):
        raise ValueError(f"ffprobe finds no video in {path}: {p.stderr.strip()[-300:]}") from None
    if any(abs(side.get("rotation", 0)) % 180 == 90 for side in stream.get("side_data_list", [])):
        width, height = height, width
    pts = sorted(float(k["pts_time"]) for k in data.get("packets", []) if k.get("pts_time") not in (None, "N/A"))
    times = [t - pts[0] for t in pts] if pts else [0.0]  # no packet times: a still image
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    return Video(width, height, times, gaps[len(gaps) // 2] if gaps else 1 / 60)


def frames(path, width: int, height: int, ffmpeg: str = "ffmpeg") -> Iterator[np.ndarray]:
    """Every decoded frame in order, nothing dropped or repeated. Raises ValueError when the decode fails."""
    size = width * height
    with tempfile.TemporaryFile() as errors:
        p = subprocess.Popen([ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode",
                              "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                             stdout=subprocess.PIPE, stderr=errors)
        try:
            while True:
                buffer = p.stdout.read(size)
                if len(buffer) < size:
                    break
                yield np.frombuffer(buffer, np.uint8).reshape(height, width)
        except GeneratorExit:
            p.kill()
            raise
        finally:
            p.stdout.close()
            p.wait()
        if p.returncode:
            errors.seek(0)
            raise ValueError("ffmpeg could not decode the file: "
                             + errors.read().decode(errors="replace").strip()[-400:])


def grab(path, t: float, width: int, height: int, ffmpeg: str = "ffmpeg") -> np.ndarray:
    """The frame shown at `t` seconds. Raises ValueError past the end."""
    raw = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                          "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    if len(raw) < width * height:
        raise ValueError(f"no frame at {t:.3f} s in {path}: check the time against the file's length")
    return np.frombuffer(raw[:width * height], np.uint8).reshape(height, width)
