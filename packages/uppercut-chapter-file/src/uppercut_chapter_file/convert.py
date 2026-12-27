"""Chapters from and to the other places they live: YouTube text, ffprobe and yt-dlp."""

import math
import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Final

from uppercut_chapter_file.model import Chapter

YOUTUBE_FEWEST: Final[int] = 3
YOUTUBE_SHORTEST_S: Final[int] = 10

# Minutes go past 59 when there are no hours: a list for a long video may say 75:30.
_LINE: Final[re.Pattern[str]] = re.compile(r"(?:([0-9]{1,4}):)?([0-9]{1,4}):([0-5][0-9])\s+(?:[-\N{EN DASH}|]\s+)?(\S.*)")
# Such a line was meant to be a chapter, so passing over it would make the one before it too long.
_ALMOST: Final[re.Pattern[str]] = re.compile(r"(?:[0-9]{1,4}:)?[0-9]{1,4}:[0-9]{2}(?:\s.*)?")


def chapters_from_text(text: str, duration_ms: int) -> list[Chapter]:
    """Read `0:00 Title` lines, as in a YouTube description, or the same on one line with ` | ` between them.

    Lines that do not begin with a time are passed over, so a whole description will do. The text has no ends, so each
    chapter runs to the next one and the last to the end of the recording. Raises `ValueError` when no line has a time,
    or a time is not after the one before it, has no title, or has more than 59 seconds.
    """
    starts: list[tuple[int, str]] = []
    for line in re.split(r"\r?\n|\s\|\s(?=[0-9]+:[0-5][0-9])", text):
        match: re.Match[str] | None = _LINE.fullmatch(line.strip())
        if match is None:
            if _ALMOST.fullmatch(line.strip()):
                raise ValueError(f"a time without a title, or with more than 59 seconds: {line.strip()}")
            continue
        hours: int = int(match[1] or 0)
        minutes: int = int(match[2])
        if match[1] is not None and minutes >= 60:
            raise ValueError(f"minutes stop at 59 after hours: {line.strip()}")
        starts.append((((hours * 60 + minutes) * 60 + int(match[3])) * 1000, match[4].rstrip()))
    if not starts:
        raise ValueError("no line begins with a time like 0:00")
    return _run_together(starts, duration_ms)


def text_problems(chapters: Sequence[Chapter]) -> list[str]:
    """Why YouTube would not show these chapters: it wants the first at 0:00, three or more, and 10 seconds each."""
    problems: list[str] = []
    if not chapters or chapters[0].start_ms >= 1000:
        problems.append("the first chapter does not start at 0:00")
    if len(chapters) < YOUTUBE_FEWEST:
        count: str = "1 chapter" if len(chapters) == 1 else f"{len(chapters)} chapters"
        problems.append(f"{count}, and YouTube wants {YOUTUBE_FEWEST} or more")
    starts: list[int] = [chapter.start_ms // 1000 for chapter in chapters]
    ends: list[int] = [*starts[1:], *(chapter.end_ms // 1000 for chapter in chapters[-1:])]
    for chapter, start, end in zip(chapters, starts, ends, strict=True):
        if end - start < YOUTUBE_SHORTEST_S:
            problems.append(f'"{chapter.name}" is {end - start} s, and YouTube wants {YOUTUBE_SHORTEST_S} or more')
    return problems


def chapters_to_text(chapters: Sequence[Chapter]) -> str:
    """`0:00 Title` lines for a YouTube description. Raises `ValueError` when YouTube would not show them."""
    problems: list[str] = text_problems(chapters)
    if problems:
        raise ValueError("; ".join(problems))
    return "".join(f"{_short_time(chapter.start_ms // 1000)} {_one_line(chapter.name)}\n" for chapter in chapters)


def chapters_from_media(info: object, duration_ms: int | None = None) -> list[Chapter]:
    """Read the `chapters` that ffprobe (`-show_chapters -of json`) and yt-dlp (`info.json`) give, in seconds.

    A chapter without an end runs to the next one, and the last to `duration_ms`. One without a title is "Chapter 3".
    Raises `ValueError` when there are none, or when a time is missing or odd.
    """
    entries: object = info.get("chapters") if isinstance(info, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError("no chapters in there")
    starts: list[int] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "start_time" not in entry:
            raise ValueError(f"chapters[{index}] has no start_time")
        starts.append(_milliseconds(entry["start_time"], f"chapters[{index}].start_time"))
    chapters: list[Chapter] = []
    for index, entry in enumerate(entries):
        following: int | None = starts[index + 1] if index + 1 < len(starts) else duration_ms
        given: object = entry.get("end_time")
        end_ms: int | None = following if given is None else _milliseconds(given, f"chapters[{index}].end_time")
        if end_ms is None:
            raise ValueError("the last chapter has no end; say how long the recording is")
        if end_ms <= starts[index]:
            raise ValueError(f"chapters[{index}] does not end after it starts")
        chapters.append(Chapter(_title(entry) or f"Chapter {index + 1}", starts[index], end_ms))
    return chapters


def _run_together(starts: Sequence[tuple[int, str]], duration_ms: int) -> list[Chapter]:
    ends: list[int] = [*(start_ms for start_ms, _ in starts[1:]), duration_ms]
    chapters: list[Chapter] = []
    for (start_ms, name), end_ms in zip(starts, ends, strict=True):
        if end_ms <= start_ms:
            raise ValueError(f'"{name}" starts at {_short_time(start_ms // 1000)}, and nothing comes after it')
        chapters.append(Chapter(name, start_ms, end_ms))
    return chapters


def _title(entry: dict[object, object]) -> str:
    tags: object = entry.get("tags")
    title: object = tags.get("title") if isinstance(tags, dict) else entry.get("title")
    return title.strip() if isinstance(title, str) else ""


def _milliseconds(seconds: object, where: str) -> int:
    """ffprobe writes seconds as text and yt-dlp as a number. Decimal, because 4.35 * 1000 is 4350.000000000001."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float, str)):
        raise ValueError(f"{where} is not a number of seconds")
    try:
        exact: Decimal = Decimal(str(seconds))
    except InvalidOperation:
        raise ValueError(f"{where} is not a number of seconds") from None
    if not exact.is_finite() or not 0 <= exact < 10**9:
        raise ValueError(f"{where} is not a number of seconds")
    return math.floor(exact * 1000 + Decimal("0.5"))


def _short_time(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def _one_line(name: str) -> str:
    return " ".join(name.split())
