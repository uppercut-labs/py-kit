"""Caption times, always as whole milliseconds.

Seconds become milliseconds once, on the way in, by one rounding rule. Every printed time is then plain whole-number
arithmetic, so a time just under a full minute can never print as `00:00:60,000`.
"""

from __future__ import annotations

import math
import re
from typing import Final

from .model import TranscriptError

MS_PER_SECOND: Final[int] = 1000
TIME: Final[re.Pattern[str]] = re.compile(r"(?:(\d+):)?([0-5]\d):([0-5]\d)[.,](\d{3})")


def to_ms(seconds: float) -> int:
    """Seconds as whole milliseconds, halves rounded up."""
    if not math.isfinite(seconds) or seconds < 0:
        raise TranscriptError(f"a time must be 0 seconds or more, not {seconds}")
    return math.floor(seconds * MS_PER_SECOND + 0.5)


def parse_time(text: str) -> int:
    """`01:02:03,456`, `01:02:03.456` or `02:03.456` as milliseconds."""
    found: re.Match[str] | None = TIME.fullmatch(text)
    if found is None:
        raise TranscriptError(f"{text!r} is not a caption time (minutes and seconds go up to 59, with three decimals)")
    hours, minutes, seconds, ms = (int(part or 0) for part in found.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * MS_PER_SECOND + ms


def srt_time(ms: int) -> str:
    """Milliseconds as SRT writes them: `01:02:03,456`."""
    return _clock(ms, ",")


def vtt_time(ms: int) -> str:
    """Milliseconds as WebVTT writes them: `01:02:03.456`."""
    return _clock(ms, ".")


def ass_time(ms: int) -> str:
    """Milliseconds as an ASS file writes them, in hundredths: `1:02:03.46`."""
    _refuse_negative(ms)
    hundredths: int = (ms + 5) // 10
    minutes, rest = divmod(hundredths, 6000)
    return f"{minutes // 60}:{minutes % 60:02d}:{rest // 100:02d}.{rest % 100:02d}"


def _clock(ms: int, separator: str) -> str:
    _refuse_negative(ms)
    seconds, rest = divmod(ms, MS_PER_SECOND)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}{separator}{rest:03d}"


def _refuse_negative(ms: int) -> None:
    if ms < 0:
        raise TranscriptError(f"a caption time cannot be negative ({ms} ms)")
