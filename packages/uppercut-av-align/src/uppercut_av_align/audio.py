"""Decoding with ffmpeg. Needs ffmpeg and ffprobe on PATH."""

from __future__ import annotations

import json
import os
import subprocess

import numpy as np
from numpy.typing import NDArray

Samples = NDArray[np.float32]


def _run(command: list[str]) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(command, capture_output=True, check=False)
    except FileNotFoundError:
        raise RuntimeError(f"{command[0]} was not found on PATH") from None


def _reason(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode(errors="replace").strip()[-400:]


def decode_mono(path: str | os.PathLike[str], rate: int, *, stream: int = 0, filters: str = "") -> Samples:
    """Mono float samples of one audio stream, with sample 0 at the file's own zero.

    Audio that starts later than the picture is padded, so a time in the
    samples is the same time in the picture. A file without audio gives an
    empty array.
    """
    if stream < 0:
        raise ValueError("stream must not be negative")
    probe = _run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)])
    if probe.returncode:
        raise RuntimeError(f"could not read {path}: {_reason(probe)}")
    streams = len(probe.stdout.split())
    if not streams:
        return np.zeros(0, np.float32)
    if stream >= streams:
        raise ValueError(f"{path} has {streams} audio stream(s), so there is no stream {stream}")
    chain = ",".join(part for part in ("aresample=async=1:first_pts=0", filters, f"aresample={rate}") if part)
    result = _run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", f"0:a:{stream}", "-ac", "1",
                   "-af", chain, "-f", "f32le", "-"])
    if result.returncode:
        raise RuntimeError(f"could not decode {path}: {_reason(result)}")
    return np.frombuffer(result.stdout, np.float32)


def media_seconds(path: str | os.PathLike[str]) -> float:
    """Length of the picture, or of the file when it has none."""
    result = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration:format=duration",
                   "-of", "json", str(path)])
    if result.returncode:
        raise RuntimeError(f"could not read {path}: {_reason(result)}")
    data = json.loads(result.stdout)
    streams = data.get("streams") or [{}]
    value = streams[0].get("duration") or data.get("format", {}).get("duration")
    if value is None:
        raise RuntimeError(f"could not read the duration of {path}")
    return float(value)
