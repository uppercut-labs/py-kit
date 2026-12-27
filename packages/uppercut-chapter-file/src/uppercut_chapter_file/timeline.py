"""Whether chapters fit each other and the recording."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from uppercut_chapter_file.model import Chapter

MOST_CHAPTERS: Final[int] = 255
SHORTEST_MS: Final[int] = 1000

TimelineRule: TypeAlias = Literal["too-many", "too-short", "overlap", "past-the-end"]


@dataclass(frozen=True)
class TimelineProblem:
    """`chapter` counts from 0, as in chapters[0], and is `None` for the list as a whole."""

    rule: TimelineRule
    chapter: int | None

    def __str__(self) -> str:
        said: dict[TimelineRule, str] = {
            "too-many": f"more than {MOST_CHAPTERS} chapters",
            "too-short": "shorter than a second",
            "overlap": "starts before the one before it ends",
            "past-the-end": "ends after the recording does",
        }
        return said[self.rule] if self.chapter is None else f"chapters[{self.chapter}]: {said[self.rule]}"


def timeline_problems(chapters: Sequence[Chapter], duration_ms: int | None = None) -> list[TimelineProblem]:
    """Everything wrong with the order and length of the chapters. Gaps between them are fine.

    Without `duration_ms` nothing is known about the end of the recording, and nothing is said about it.
    """
    problems: list[TimelineProblem] = []
    if len(chapters) > MOST_CHAPTERS:
        problems.append(TimelineProblem("too-many", None))
    for index, chapter in enumerate(chapters):
        if chapter.end_ms - chapter.start_ms < SHORTEST_MS:
            problems.append(TimelineProblem("too-short", index))
        if index > 0 and chapter.start_ms < chapters[index - 1].end_ms:
            problems.append(TimelineProblem("overlap", index))
        if duration_ms is not None and chapter.end_ms > duration_ms:
            problems.append(TimelineProblem("past-the-end", index))
    return problems
