"""Offset and clock drift between two recordings of the same sound.

Two recorders run on two clocks, so one offset measured at one place is not
proof for the rest: in one take it grew from 5.50 to 6.56 s. The recordings
are compared in windows from start to end, then described as one offset, a
steady drift, or clocks that jumped.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, Literal, NamedTuple, Sequence, TypeAlias

import numpy as np
from numpy.typing import NDArray

from .audio import Samples, decode_mono, media_seconds

RATE: Final[int] = 8000
HALF_FRAME: Final[float] = 1 / 120  # half a frame at 60 fps
WINDOW: Final[float] = 4.0
MIN_SCORE: Final[float] = 0.2
_VOICE_BAND: Final[str] = "highpass=f=120,lowpass=f=2800"

Kind: TypeAlias = Literal["one offset", "steady drift", "uneven"]
Span: TypeAlias = tuple[float, float]
Signal: TypeAlias = NDArray[np.floating]


class Window(NamedTuple):
    """Where one stretch of the recording was found: its second, the offset there and the match score (0 to 1)."""

    at: float
    offset: float
    score: float


@dataclass(frozen=True)
class Alignment:
    """``reference time = recording time * rate + offset``."""

    kind: Kind
    offset: float
    rate: float
    spread: float
    residual: float
    windows: tuple[Window, ...]
    recording_only: tuple[Span, ...] = ()
    """Seconds of the recording that the reference does not cover."""
    reference_only: tuple[Span, ...] = ()
    """Seconds of the reference that the recording does not cover."""

    @property
    def ppm(self) -> float:
        """Drift in parts per million."""
        return (self.rate - 1) * 1e6

    @property
    def jump(self) -> tuple[Window, Window]:
        """The two neighbouring windows between which the offset changes most."""
        return max(zip(self.windows, self.windows[1:]), key=lambda pair: abs(pair[1].offset - pair[0].offset))

    def to_dict(self) -> dict[str, object]:
        return {**asdict(self), "ppm": round(self.ppm, 1)}


def best_match(template: Signal, search: Signal) -> tuple[int, float]:
    """(index, score) of the best place for ``template`` inside ``search``.

    Normalised correlation, so level does not matter; either polarity counts.
    """
    n = len(template)
    if n == 0 or len(search) < n:
        return 0, 0.0
    search = np.asarray(search, np.float64)
    t = np.asarray(template, np.float64) - np.mean(template)
    size = 1 << int(np.ceil(np.log2(len(search) + n)))
    raw = np.fft.irfft(np.fft.rfft(search, size) * np.conj(np.fft.rfft(t, size)), size)[:len(search) - n + 1]
    sums, squares = np.cumsum(np.r_[0, search]), np.cumsum(np.r_[0, search**2])
    total, power = sums[n:] - sums[:-n], squares[n:] - squares[:-n]
    norm = np.sqrt(np.maximum(power - total**2 / n, 1e-12) * max(float(t @ t), 1e-12))
    score = np.abs(raw / norm)
    i = int(np.argmax(score))
    return i, float(score[i])


def _envelope(x: Samples) -> Signal:
    n = len(x) // 80
    return np.log10(np.sqrt((x[:n * 80].reshape(n, 80).astype(np.float64) ** 2).mean(axis=1)) + 1e-4)


def _rough(reference: Samples, recording: Samples) -> Window:
    """The offset from loudness alone, at any lag, and the recording second it was found at.

    Pieces of the shorter one are looked for in the longer one, so a short
    clip is found anywhere inside a long recording.
    """
    ref, rec = _envelope(reference), _envelope(recording)
    short, long = (rec, ref) if len(rec) <= len(ref) else (ref, rec)
    n = min(len(short) // 3, 3000)  # short enough to sit wholly inside the overlap
    best = Window(0.0, 0.0, 0.0)
    if n < 50:
        return best
    for at in np.linspace(0, len(short) - n, 9).astype(int).tolist():
        i, score = best_match(short[at:at + n], long)
        if score > best.score:
            in_ref, in_rec = (i, at) if short is rec else (at, i)
            best = Window((in_rec + n / 2) / 100, (in_ref - in_rec) / 100, score)
    return best


def _compare(reference: Samples, recording: Samples, offset: float, slope: float, found_at: float, reach: float) -> list[Window]:
    """Match up to 12 windows, outwards from ``found_at``.

    With a slope, each is looked for on that line; without one the search
    follows what the last window found.
    """
    lo, hi = max(0.0, -offset), min(len(recording) / RATE, len(reference) / RATE - offset)
    if hi - lo < 0.5:
        return []
    length = min(WINDOW, max((hi - lo) / 3, 0.5))
    count = 12 if hi - lo > 6 * length else max(int((hi - lo) / length * 2), 3)
    slots = np.linspace(lo, hi - length, count)
    n = int(length * RATE)
    start, found = int(np.argmin(np.abs(slots - found_at))), set()
    for order in (range(start, count), range(start - 1, -1, -1)):
        here = offset
        for k in order:
            t0 = _loudest(recording, slots[k], min(slots[k] + (hi - lo) / count, hi - length), n)
            a = int(t0 * RATE)
            piece = recording[a:a + n]
            # The recording as the reference's clock plays it, so a drifting window lines up over its whole length.
            template = np.interp(np.arange(n) / (1 + slope), np.arange(len(piece)), piece) if slope else piece
            expect = t0 * (1 + slope) + (offset if slope else here)
            b = max(int((expect - reach) * RATE), 0)
            i, score = best_match(template, reference[b:int((expect + length + reach) * RATE)])
            if score >= MIN_SCORE:
                here = (b + i - a) / RATE
                found.add(Window(round(float(t0), 3), round(float(here), 5), round(score, 3)))
    return sorted(found)


def _loudest(x: Samples, start: float, end: float, n: int) -> float:
    """The start of the loudest ``n`` samples between two seconds: silence matches anything."""
    return float(max(np.arange(start, end + 0.01, n / RATE / 4), key=lambda s: float((x[int(s * RATE):int(s * RATE) + n] ** 2).sum())))


def fit_windows(windows: Sequence[Window], tolerance: float = HALF_FRAME) -> Alignment:
    """Describe the windows as one offset, a steady drift, or an uneven clock."""
    if len(windows) < 3:
        raise ValueError(f"only {len(windows)} windows matched; the overlap is too short or too quiet to line up")
    t, o = np.array([w.at for w in windows]), np.array([w.offset for w in windows])
    spread, middle = float(np.ptp(o)), float(np.median(o))
    if spread <= tolerance:
        return Alignment("one offset", round(middle, 5), 1.0, round(spread, 5), round(float(np.abs(o - middle).max()), 5), tuple(windows))
    slope, base = np.polyfit(t, o, 1)
    off = float(np.abs(o - (slope * t + base)).max())
    return Alignment("steady drift" if off <= tolerance else "uneven", round(float(base), 5), round(1 + float(slope), 8),
                     round(spread, 5), round(off, 5), tuple(windows))


def _sharpest_slope(reference: Samples, recording: Samples, windows: Sequence[Window], found_at: float) -> float:
    """The drift whose stretch lines three windows up best, on a grid of 200 ppm.

    Drift blurs a window until a neighbouring period of the voice matches as
    well as the right one; the right stretch makes the match sharp again.
    """
    middle = sorted(windows, key=lambda w: abs(w.at - found_at))[:3]

    def score(slope: float) -> float:
        total = 0.0
        for w in middle:
            piece = recording[int(w.at * RATE):int((w.at + WINDOW) * RATE)]
            template = np.interp(np.arange(len(piece)) / (1 + slope), np.arange(len(piece)), piece)
            b = max(int((w.at + w.offset - 0.1) * RATE), 0)
            total += best_match(template, reference[b:b + len(piece) + int(0.2 * RATE)])[1]
        return total

    return float(max(np.arange(-2000, 2001, 200) / 1e6, key=score))


def _follow_drift(reference: Samples, recording: Samples, windows: list[Window], found_at: float) -> list[Window]:
    """The windows measured again along a drift line, when one explains them; else the windows as they were."""
    slope = _sharpest_slope(reference, recording, windows, found_at)
    near = [w for w in windows if abs(w.at - found_at) < 15] or windows
    for reach in (0.1, 0.03, 0.03):
        offset = float(np.median([w.offset - slope * w.at for w in near]))
        again = _compare(reference, recording, offset, slope, found_at, reach)
        if len(again) < 3:
            break
        if fit_windows(again).kind != "uneven" and len(again) >= 0.8 * len(windows):
            return again
        slope = float(np.median([(q.offset - p.offset) / (q.at - p.at) for i, p in enumerate(again) for q in again[i + 1:] if q.at > p.at]))
    return windows


def _uncovered(spans: Sequence[Span], end: float) -> tuple[Span, ...]:
    clipped = ((max(a, 0.0), min(b, end)) for a, b in spans)
    return tuple((round(a, 2), round(b, 2)) for a, b in clipped if b - a > 0.05)


def align(reference: Samples, recording: Samples, *, reference_seconds: float | None = None) -> Alignment:
    """Align two mono 8 kHz recordings of the same event.

    ``reference_seconds`` is the length to report coverage against, when a
    picture is shorter or longer than its sound. Raises ValueError when they
    do not sound alike.
    """
    rough = _rough(reference, recording)
    if rough.score < 0.4:
        raise ValueError(f"these two recordings do not sound alike (best match {rough.score:.2f})")
    windows = _compare(reference, recording, rough.offset, 0.0, rough.at, 0.5)
    fit = fit_windows(windows)
    if fit.kind == "uneven":
        fit = fit_windows(_follow_drift(reference, recording, windows, rough.at))
    seconds, length = reference_seconds or len(reference) / RATE, len(recording) / RATE
    starts, ends = (0 - fit.offset) / fit.rate, (seconds - fit.offset) / fit.rate
    first, last = fit.offset, length * fit.rate + fit.offset
    return Alignment(fit.kind, fit.offset, fit.rate, fit.spread, fit.residual, fit.windows,
                     _uncovered([(0, starts), (ends, length)], length), _uncovered([(0, first), (last, seconds)], seconds))


def align_files(reference: str | os.PathLike[str], recording: str | os.PathLike[str], *, reference_stream: int = 0, recording_stream: int = 0) -> Alignment:
    """Align two media files by the voice band of one audio stream each."""
    sound = []
    for path, stream in ((reference, reference_stream), (recording, recording_stream)):
        samples = decode_mono(path, RATE, stream=stream, filters=_VOICE_BAND)
        if not len(samples):
            raise ValueError(f"{path} has no sound")
        sound.append(samples)
    return align(sound[0], sound[1], reference_seconds=media_seconds(reference))


def write_synced(
    reference: str | os.PathLike[str],
    recording: str | os.PathLike[str],
    alignment: Alignment,
    out: str | os.PathLike[str],
    *,
    recording_stream: int = 0,
) -> None:
    """Write the reference's picture, untouched, with the recording under it as its only sound.

    The picture is copied with its own timestamps. The recording is shifted,
    resampled to the reference's clock, and padded or trimmed to the picture.
    """
    if alignment.kind == "uneven":
        raise ValueError("the clocks jump, so no single shift lines these up; split the recording at the jump")
    rate = 48000
    chain = [f"aresample={rate}"]
    if alignment.rate != 1:  # asetrate takes whole hertz: at 384 kHz it lands within 1.3 ppm
        chain = ["aresample=384000", f"asetrate={round(384000 / alignment.rate)}", f"aresample={rate}"]
    if alignment.offset >= 0:
        chain.append(f"adelay={alignment.offset * 1000:.3f}:all=1")
    else:
        chain.append(f"atrim=start={-alignment.offset:.6f},asetpts=PTS-STARTPTS")
    chain += ["apad", f"atrim=end={media_seconds(reference):.6f}"]
    lossless = Path(out).suffix.lower() in (".mov", ".mkv")
    codec = ["-c:a", "pcm_s24le"] if lossless else ["-c:a", "aac", "-b:a", "256k"]
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(reference), "-i", str(recording), "-filter_complex",
         f"[1:a:{recording_stream}]{','.join(chain)}[a]", "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", *codec, str(out)],
        capture_output=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"could not write {out}: {result.stderr.decode(errors='replace').strip()[-400:]}")
