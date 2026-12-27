"""How loud a recording is, in steps of 10 ms, read with ffmpeg."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from operator import mul
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Final

STEP_MS: Final[int] = 10
SILENT_DB: Final[float] = -120.0
FULL_SCALE: Final[float] = 0.999
FLAT_SAMPLES: Final[int] = 3
"""This many full-scale samples in a row are a flattened wave. One alone is only a loud sound."""
LENGTH_SLACK_MS: Final[int] = 250
"""How much shorter than it says a whole recording may be: some encoders round their length up."""
LOG_LINE: Final[re.Pattern[str]] = re.compile(r"\[(error|fatal|warning)\] (.*)")
CUT_WAVE: Final[str] = "corrupt input packet"
"""What ffmpeg says, as a warning, of a WAV that ends before its header says."""
OPEN_WAVE: Final[str] = "Ignoring maximum wav data size"
"""A WAV that was written into a pipe never knew its length, so its end cannot come too early."""
GUESSED_LENGTH: Final[str] = "Estimating duration from bitrate"


class SpeechCheckError(Exception):
    """The check could not run: a missing tool, a file without sound, an empty script."""


@dataclass(frozen=True)
class Levels:
    """The loudness of each 10 ms step in dBFS, over all channels."""

    db: tuple[float, ...]
    duration_ms: int
    clipped_ms: tuple[int, ...] = ()
    """Where the wave is flattened at full scale."""

    def silences(self, below_db: float, at_least_ms: int) -> tuple[tuple[int, int], ...]:
        """Every quiet stretch, as start and end."""
        found: list[tuple[int, int]] = []
        start: int | None = None
        for number, level in enumerate((*self.db, math.inf)):
            if level < below_db:
                start = number if start is None else start
            elif start is not None:
                end_ms: int = min(number * STEP_MS, self.duration_ms)
                if end_ms - start * STEP_MS >= at_least_ms:
                    found.append((start * STEP_MS, end_ms))
                start = None
        return tuple(found)

    def sound(self, below_db: float) -> tuple[int, int] | None:
        """Where the first sound starts and the last one ends, or None when there is none."""
        loud: list[int] = [number for number, level in enumerate(self.db) if level >= below_db]
        return (loud[0] * STEP_MS, min((loud[-1] + 1) * STEP_MS, self.duration_ms)) if loud else None

    def loudest(self, start_ms: int, end_ms: int) -> float:
        """The loudest step between two times."""
        first: int = max(start_ms, 0) // STEP_MS
        return max(self.db[first : max(first + 1, -(-end_ms // STEP_MS))], default=SILENT_DB)


def read_levels(path: Path) -> Levels:
    """Decodes the first audio stream of a sound or video file and measures it.

    A recording that is damaged or cut off is an error. ffmpeg exits with 0 for most of those, and what is missing
    would otherwise look like silence, or like a shorter recording.
    """
    rate, channels, stated_ms = _audio_format(path)
    command: list[str] = ["ffmpeg", "-nostdin", "-nostats", "-hide_banner", "-v", "repeat+level+warning"]
    # The file: prefix keeps a name such as "take 1:2.wav" or "-take.wav" from being read as an address or an option.
    command += ["-i", f"file:{path}", "-map", "0:a:0", "-f", "f32le", "-"]
    db: list[float] = []
    clipped: list[int] = []
    samples: int = 0
    # A damaged file can fill a pipe with messages while the sound is still being read, so they go to a file.
    plain: dict[str, str] = {**os.environ, "AV_LOG_FORCE_NOCOLOR": "1"}
    with (
        TemporaryFile() as messages,
        subprocess.Popen(command, stdout=subprocess.PIPE, stderr=messages, env=plain) as process,
    ):
        if process.stdout is None:
            raise SpeechCheckError("ffmpeg gave no output")
        while step := _read_step(process.stdout, ((len(db) + 1) * rate // 100 - len(db) * rate // 100) * channels):
            power: float = sum(map(mul, step, step)) / len(step)
            is_full: bool = max(step) >= FULL_SCALE or min(step) <= -FULL_SCALE
            if is_full and any(_is_flat(step[channel::channels]) for channel in range(channels)):
                clipped.append(len(db) * STEP_MS)
            db.append(max(10 * math.log10(power), SILENT_DB) if power > 0 else SILENT_DB)
            samples += len(step) // channels
        process.wait()
        messages.seek(0)
        log: str = messages.read().decode("utf-8", "replace").strip()
    if process.returncode != 0:
        raise SpeechCheckError(f"ffmpeg could not read {path}: {log[-500:]}")
    if not db:
        raise SpeechCheckError(f"{path} has no sound in it")
    duration_ms: int = samples * 1000 // rate
    damage: str | None = _damage(log, duration_ms, stated_ms)
    if damage is not None:
        raise SpeechCheckError(f"{path} is damaged or cut off: {damage}")
    return Levels(tuple(db), duration_ms, tuple(clipped))


def _damage(log: str, duration_ms: int, stated_ms: int | None) -> str | None:
    """What is wrong with a recording that ffmpeg read to the end, by its messages and by the length the file states."""
    said: list[str] = []
    for line in log.splitlines():
        found: re.Match[str] | None = LOG_LINE.search(line)
        if found is None:
            continue
        if found[1] != "warning" or (found[2].startswith(CUT_WAVE) and OPEN_WAVE not in log):
            said.append(found[2].strip())
    if said:
        return "; ".join(dict.fromkeys(said))[:500]
    if stated_ms is not None and GUESSED_LENGTH not in log and stated_ms - duration_ms > LENGTH_SLACK_MS:
        return f"it says it lasts {stated_ms / 1000:.2f} s, and only {duration_ms / 1000:.2f} s came out"
    return None


def _read_step(stream: IO[bytes], count: int) -> array[float]:
    step: array[float] = array("f")
    data: bytes = stream.read(count * step.itemsize)
    step.frombytes(data[: len(data) // step.itemsize * step.itemsize])
    return step


def _is_flat(samples: Sequence[float]) -> bool:
    run: int = 0
    for sample in samples:
        run = run + 1 if abs(sample) >= FULL_SCALE else 0
        if run == FLAT_SAMPLES:
            return True
    return False


def _audio_format(path: Path) -> tuple[int, int, int | None]:
    """Sample rate, channel count, and the length of the sound in milliseconds when the file states one."""
    if not path.is_file():
        raise SpeechCheckError(f"{path} does not exist")
    command: list[str] = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", f"file:{path}"]
    try:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except FileNotFoundError as error:
        raise SpeechCheckError("ffmpeg and ffprobe are needed, and ffprobe is not on PATH") from error
    if done.returncode != 0:
        raise SpeechCheckError(f"ffprobe could not read {path}: {done.stderr.strip()[-500:]}")
    answer: object = json.loads(done.stdout)
    listed: object = answer.get("streams") if isinstance(answer, dict) else None
    streams: list[dict[str, object]] = [s for s in listed if isinstance(s, dict)] if isinstance(listed, list) else []
    sound: dict[str, object] | None = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if sound is None:
        raise SpeechCheckError(f"{path} has no audio stream")
    length: object = sound.get("duration")
    if length is None and len(streams) == 1 and isinstance(answer, dict):  # Beside a picture, it is the length of both.
        length = answer.get("format", {}).get("duration")
    stated_ms: int | None = None if length is None else round(float(str(length)) * 1000)
    return int(str(sound["sample_rate"])), int(str(sound["channels"])), stated_ms
