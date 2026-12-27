"""Where speech is, measured on pitch rather than level.

A level threshold counts breaths, lip noise and room tone (-35 to -45 dBFS on a
close microphone) as speech. Here a 10 ms frame is speech when it is

- pitched: normalised autocorrelation above 0.45 at a lag in 70 to 300 Hz (a
  higher voice is still found at twice its period) and louder than -40 dBFS, or
- a loud unvoiced burst (above -38 dBFS: s, sh, k, t) within 150 ms of a
  pitched frame.

Breath, room noise and a stop's closure are not speech. Frame ``i`` covers
``[i / 100, (i + 1) / 100)`` seconds; the autocorrelation window is 40 ms
around its start, at 16 kHz. Fifteen minutes of audio take about 2 s.
"""

from __future__ import annotations

import os
from typing import Final, NamedTuple, Sequence, TypedDict

import numpy as np

from .audio import Samples, decode_mono

SPEECH_RATE: Final[int] = 16000
HOP: Final[float] = 0.01
_FRAME: Final[int] = int(SPEECH_RATE * HOP)
_CHUNK: Final[int] = 4096


class Word(TypedDict):
    """A word with its start and end in seconds. Other keys are left alone."""

    s: float
    e: float


class MovedWord(NamedTuple):
    word: Word
    start: float
    end: float


def decode_speech(path: str | os.PathLike[str]) -> Samples:
    """Mono 16 kHz samples of a media file, ready for :class:`Speech`."""
    return decode_mono(path, SPEECH_RATE)


class Speech:
    """Speech frames of a recording: ``speech`` and ``pitched`` (bool), ``pitch`` (Hz) and ``db`` per 10 ms."""

    def __init__(
        self,
        samples: Samples,
        *,
        f0: tuple[float, float] = (70, 300),
        periodicity: float = 0.45,
        voiced_db: float = -40.0,
        burst_db: float = -38.0,
        near: float = 0.15,
    ) -> None:
        x = np.asarray(samples, np.float32)
        n = len(x) // _FRAME
        self.duration = len(x) / SPEECH_RATE
        self.db, self.periodicity, lag = _measure(x, n, int(SPEECH_RATE // f0[1]), int(SPEECH_RATE // f0[0]))
        hz = SPEECH_RATE / np.maximum(lag, 1)
        voiced = (self.periodicity > periodicity) & (hz >= f0[0]) & (hz <= f0[1])
        self.pitch = np.where(voiced, hz, 0.0)
        self.pitched = voiced & (self.db > voiced_db)
        reach = int(round(near / HOP))
        spread = np.convolve(self.pitched.astype(np.int32), np.ones(2 * reach + 1, np.int32))[reach:reach + n] if n else np.zeros(0)
        self.speech = self.pitched | ((self.db > burst_db) & (spread > 0))
        self._on = np.flatnonzero(self.speech)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> Speech:
        return cls(decode_speech(path))

    def index(self, t: float) -> int:
        """The frame that holds second ``t``, clamped to the recording."""
        return int(min(max(np.floor(t / HOP + 1e-9), 0), len(self.speech)))

    def first(self, start: float, end: float) -> float | None:
        """Time of the first speech frame in ``[start, end)``, or None."""
        j = np.searchsorted(self._on, self.index(start))
        return float(self._on[j] * HOP) if j < len(self._on) and self._on[j] < self.index(end) else None

    def last(self, start: float, end: float) -> float | None:
        """End of the last speech frame in ``[start, end)``, or None."""
        j = np.searchsorted(self._on, self.index(end)) - 1
        return float((self._on[j] + 1) * HOP) if j >= 0 and self._on[j] >= self.index(start) else None

    def pause_at(self, t: float) -> tuple[float, float] | None:
        """(start, end) of the pause that holds ``t``; None when ``t`` falls in speech."""
        i = self.index(t)
        if i < len(self.speech) and self.speech[i]:
            return None
        j = np.searchsorted(self._on, i)
        start = float((self._on[j - 1] + 1) * HOP) if j > 0 else 0.0
        end = float(self._on[j] * HOP) if j < len(self._on) else self.duration
        return start, end

    def runs(self, start: float, end: float, min_pause: float = 0.15) -> list[tuple[float, float]]:
        """The stretches of speech in ``[start, end)``.

        A pause shorter than ``min_pause``, such as a stop's closure inside a
        word, is part of a run.
        """
        i, j = self.index(start), self.index(end)
        out: list[list[int]] = []
        for f in self._on[np.searchsorted(self._on, i):np.searchsorted(self._on, j)].tolist():
            if out and (f - out[-1][1]) * HOP < min_pause:
                out[-1][1] = f + 1
            else:
                out.append([f, f + 1])
        return [(a * HOP, b * HOP) for a, b in out]

    def fit_words(self, words: Sequence[Word]) -> list[MovedWord]:
        """Move speech-recognition word times onto the voice, in place.

        Recognisers start a word after a pause inside the pause (0.35 s early
        in several takes) and run a last word on into the silence. A start in
        silence moves to the onset inside the word; an end more than 0.1 s
        past the voice comes back to it, plus 0.05 s for a soft consonant. A
        word with no voice inside keeps its times. Returns the words that
        moved, with their old times.
        """
        moved = []
        for word in words:
            start, end = word["s"], word["e"]
            on, off = self.first(start, end), self.last(start, end)
            if on is None or off is None:
                continue
            new = (on if on - start > 0.02 else start, off + 0.05 if end - off > 0.1 else end)
            if new != (start, end):
                word["s"], word["e"] = round(new[0], 3), round(new[1], 3)
                moved.append(MovedWord(word, start, end))
        return moved


def _measure(x: Samples, n: int, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(level in dBFS, periodicity, lag of the best period) for each 10 ms frame."""
    pad = np.concatenate([np.zeros(320, np.float32), x, np.zeros(320, np.float32)])
    centres = np.arange(n) * _FRAME + 320
    db, per, lag = np.empty(n, np.float32), np.empty(n, np.float32), np.empty(n, np.int32)
    for s in range(0, n, _CHUNK):  # chunks keep the frame matrix small
        c = centres[s:s + _CHUNK]
        rows = np.arange(len(c))
        level = pad[c[:, None] + np.arange(-80, 80)]
        db[s:s + len(c)] = 20 * np.log10(np.sqrt((level**2).mean(axis=1)) + 1e-9)
        seg = pad[c[:, None] + np.arange(-320, 320)]
        seg = seg - seg.mean(axis=1, keepdims=True)
        spec = np.fft.rfft(seg, n=1280)
        ac = np.fft.irfft(spec.real**2 + spec.imag**2, n=1280)[:, :640]  # linear autocorrelation, lags 0 to 639
        norm = ac / (ac[:, :1] + 1e-9)
        # One lag past the ceiling is searched and a maximum there rejected later: noise has no peak, only the main
        # lobe decaying from lag 0, so its maximum sits on the range's short edge.
        k = lo + norm[:, lo:hi + 1].argmax(axis=1)
        # A period peak follows a trough below zero; the main lobe of breath or rumble decays without one.
        dip = np.minimum.accumulate(norm, axis=1)[rows, k] < 0
        lag[s:s + len(c)] = k
        per[s:s + len(c)] = np.where(dip, norm[rows, k], 0.0)
    return db, per, lag


def describe(speech: Speech, start: float, end: float) -> list[str]:
    """Text rows for a stretch, 0.5 s a row.

    Per 10 ms: ``V`` voiced loud, ``v`` voiced soft, ``s`` unvoiced counted as
    speech, ``b`` unvoiced and not speech, ``.`` under -48 dB. Under it the
    level (0 = -60 dB to 9 = -15 dB and up), and pitch in Hz per 100 ms.
    """

    def mark(i: int) -> str:
        if speech.db[i] < -48:
            return "."
        if speech.pitched[i]:
            return "V" if speech.db[i] > -32 else "v"
        return "s" if speech.speech[i] else "b"

    rows = []
    frames = list(range(speech.index(start), min(speech.index(end), len(speech.speech))))
    for k in range(0, len(frames), 50):
        chunk = frames[k:k + 50]
        pitches = []
        for j in range(0, len(chunk), 10):
            found = [speech.pitch[i] for i in chunk[j:j + 10] if speech.pitched[i]]
            pitches.append(f"{int(np.median(found)) if found else 0:3d}")
        rows.append(f"{chunk[0] * HOP:8.2f} " + "".join(map(mark, chunk)).ljust(50) + "  " + " ".join(pitches))
        rows.append(" " * 9 + "".join(str(int(np.clip((speech.db[i] + 60) / 5, 0, 9))) for i in chunk))
    return rows
