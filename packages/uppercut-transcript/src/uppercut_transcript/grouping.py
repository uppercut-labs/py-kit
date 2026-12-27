"""From timed words to captions a person can read."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from .model import Cue, TranscriptError, Word

CLOSING: Final[str] = "\"')]”’"
PAUSE_MARKS: Final[tuple[str, ...]] = (",", ";", ":", "—", "–")
# What a caption costs besides itself when it stops in the middle of a phrase, so that a comma is a better place.
MID_PHRASE_COST: Final[float] = 0.25


@dataclass(frozen=True)
class CaptionStyle:
    """The limits a caption keeps. The defaults are two lines of 42 characters."""

    max_chars: int = 42
    max_lines: int = 2
    max_words: int | None = None
    max_ms: int = 7000
    gap_ms: int = 350
    """A pause longer than this starts a new caption."""
    break_after: str = ".?!"
    """A word that ends with one of these ends its caption."""
    min_ms: int = 0
    """A caption stays up at least this long when nothing follows it."""
    max_cps: float | None = None
    """Characters a second a viewer can read. A caption that is faster stays up into the pause after it."""
    between_ms: int = 0
    """Left empty between two captions."""

    def __post_init__(self) -> None:
        if min(self.max_chars, self.max_lines, self.max_ms) < 1 or (self.max_words is not None and self.max_words < 1):
            raise TranscriptError("max_chars, max_lines, max_words and max_ms must be 1 or more")
        if min(self.gap_ms, self.min_ms, self.between_ms) < 0:
            raise TranscriptError("gap_ms, min_ms and between_ms must be 0 or more")
        if self.max_cps is not None and not self.max_cps > 0:
            raise TranscriptError("max_cps must be more than 0")


DEFAULT_STYLE: Final[CaptionStyle] = CaptionStyle()


def group_words(
    words: Sequence[Word], style: CaptionStyle = DEFAULT_STYLE, *, until_ms: int | None = None
) -> tuple[Cue, ...]:
    """Words as captions.

    A long pause and the end of a sentence always start a new caption. Between those, the words are shared out over as
    few captions as possible, of about the same length and preferably ending at a comma, so that no caption holds one
    left-over word. `until_ms` is the end of the recording: no caption stays up past it.
    """
    groups: list[Sequence[Word]] = []
    run_start: int = 0
    for number, word in enumerate(words, 1):
        after: Word | None = words[number] if number < len(words) else None
        if after is None or after.start_ms - word.end_ms > style.gap_ms or _ends_with(word.text, style.break_after):
            groups += _share_out(words[run_start:number], style)
            run_start = number
    return _timed(groups, style, until_ms)


def wrap_lines(text: str, max_chars: int, max_lines: int = 2) -> tuple[str, ...]:
    """A caption's text on as few lines as fit, as even as they can be."""
    words: list[str] = text.split()
    count: int = _lines_needed(words, max_chars)
    if count > max_lines:
        raise TranscriptError(f"{text!r} does not fit on {max_lines} lines of {max_chars} characters")
    if count == 1:
        return (" ".join(words),)
    edges: list[int] = [0, *_even_breaks([len(word) for word in words], max_chars, count), len(words)]
    return tuple(" ".join(words[a:b]) for a, b in pairwise(edges))


def _even_breaks(widths: Sequence[int], max_chars: int, count: int) -> tuple[int, ...]:
    """Where to break words of these widths so that the longest and the shortest of `count` lines differ least.

    The shortest line is tried at every width from the average down. Once that alone is further from the average than
    the best answer so far, no shorter one can be better. Trying every set of breaks takes minutes for a dozen lines.
    """
    average: int = (sum(widths) + len(widths) - count) // count
    best: tuple[int, tuple[int, ...]] | None = None
    for shortest in range(min(average, max_chars), 0, -1):
        if best is not None and average - shortest > best[0]:
            break
        found: tuple[int, tuple[int, ...]] | None = _narrowest(widths, max_chars, count, shortest)
        if found is not None:
            choice: tuple[int, tuple[int, ...]] = (found[0] - shortest, found[1])
            best = choice if best is None else min(best, choice)
    if best is None:
        raise TranscriptError("the words do not fit on their lines")
    return best[1]


def _narrowest(
    widths: Sequence[int], max_chars: int, count: int, shortest: int
) -> tuple[int, tuple[int, ...]] | None:
    """The width of the longest line and the breaks, when no line may be shorter than `shortest`."""
    # From each word on, the best way to fill the lines that are left. It starts with no line left after the last word.
    rest: dict[int, tuple[int, tuple[int, ...]]] = {len(widths): (0, ())}
    for _ in range(count):
        filled: dict[int, tuple[int, tuple[int, ...]]] = {}
        for start in range(len(widths)):
            width: int = -1
            for after, word in enumerate(widths[start:], start + 1):
                width += 1 + word
                if width > max_chars:
                    break
                if width < shortest or after not in rest:
                    continue
                longest, breaks = rest[after]
                option: tuple[int, tuple[int, ...]] = (
                    max(width, longest),
                    breaks if after == len(widths) else (after, *breaks),
                )
                filled[start] = min(filled.get(start, option), option)
        rest = filled
    return rest.get(0)


def too_fast(cues: Sequence[Cue], max_cps: float) -> tuple[Cue, ...]:
    """The captions that ask for more than `max_cps` characters a second."""
    return tuple(cue for cue in cues if len(cue.text) * 1000 > max_cps * (cue.end_ms - cue.start_ms))


def replace_words(words: Sequence[Word], fixes: Sequence[tuple[str, str]]) -> tuple[Word, ...]:
    """Words with misheard phrases put right, such as `("chat gpt", "ChatGPT")`.

    Case and punctuation do not count when a phrase is looked up, and the longest phrase wins. The new words share the
    time of the old ones, and the punctuation after the old ones stays.
    """
    known: list[tuple[list[str], str]] = [([_key(part) for part in heard.split()], write) for heard, write in fixes]
    if any(not heard or not all(heard) for heard, _ in known):
        raise TranscriptError("a phrase to replace needs words with letters or digits")
    known.sort(key=lambda fix: -len(fix[0]))
    keys: list[str] = [_key(word.text) for word in words]
    fixed: list[Word] = []
    at: int = 0
    while at < len(words):
        match: tuple[list[str], str] | None = next(
            (fix for fix in known if keys[at : at + len(fix[0])] == fix[0]), None
        )
        if match is None:
            fixed.append(words[at])
            at += 1
            continue
        old: Sequence[Word] = words[at : at + len(match[0])]
        fixed += _share_time(match[1].split(), old)
        at += len(old)
    return tuple(fixed)


def _share_time(new: list[str], old: Sequence[Word]) -> list[Word]:
    if not new:
        return []
    marks: re.Match[str] | None = re.search(r"[.,?!;:]+$", old[-1].text)
    if marks is not None and not re.search(r"[.,?!;:]$", new[-1]):
        new = [*new[:-1], new[-1] + marks[0]]
    start: int = old[0].start_ms
    length: int = old[-1].end_ms - start
    return [
        Word(text, start + length * number // len(new), start + length * (number + 1) // len(new))
        for number, text in enumerate(new)
    ]


def _share_out(run: Sequence[Word], style: CaptionStyle) -> list[Sequence[Word]]:
    """Splits one run of words into the cheapest captions. `best[n]` is the cost of the first n words and where the
    last caption of that choice starts."""
    best: list[tuple[float, int]] = [(0.0, 0)]
    for end in range(1, len(run) + 1):
        options: list[tuple[float, int]] = []
        for start in range(end - 1, -1, -1):
            cost: float | None = _cost(run[start:end], style)
            if cost is None:
                break
            options.append((best[start][0] + cost, start))
        if not options:
            raise TranscriptError(f"{run[end - 1].text!r} is wider than a line of {style.max_chars} characters")
        best.append(min(options))
    groups: list[Sequence[Word]] = []
    end = len(run)
    while end:
        start = best[end][1]
        groups.insert(0, run[start:end])
        end = start
    return groups


def _cost(group: Sequence[Word], style: CaptionStyle) -> float | None:
    """One for the caption itself, a share for the room it leaves, and a share for stopping mid-phrase. None when the
    words do not fit one caption. Only a single word may last longer than `max_ms`."""
    texts: list[str] = [word.text for word in group]
    if style.max_words is not None and len(group) > style.max_words:
        return None
    if len(group) > 1 and group[-1].end_ms - group[0].start_ms > style.max_ms:
        return None
    if _lines_needed(texts, style.max_chars) > style.max_lines:
        return None
    room: float = 1 - len(" ".join(texts)) / (style.max_chars * style.max_lines + style.max_lines)
    finished: bool = _ends_with(texts[-1], ".?!") or texts[-1].rstrip(CLOSING).endswith(PAUSE_MARKS)
    return 1 + room * room + (0 if finished else MID_PHRASE_COST)


def _lines_needed(words: Sequence[str], max_chars: int) -> int:
    """How many lines the words take, or more than any limit when one word is wider than a line."""
    lines: int = 1
    width: int = -1
    for word in " ".join(words).split():
        if len(word) > max_chars:
            return 1_000_000
        if width + 1 + len(word) > max_chars:
            lines += 1
            width = -1
        width += 1 + len(word)
    return lines


def _timed(groups: Sequence[Sequence[Word]], style: CaptionStyle, until_ms: int | None) -> tuple[Cue, ...]:
    cues: list[Cue] = []
    shown_until: int = 0
    for number, group in enumerate(groups):
        text: str = " ".join(word.text for word in group)
        start: int = max(group[0].start_ms, shown_until)
        wanted: int = max(group[-1].end_ms, start + max(1, style.min_ms))
        if style.max_cps is not None:
            wanted = max(wanted, start + round(len(text) * 1000 / style.max_cps))
        limits: list[int] = [] if until_ms is None else [until_ms]
        if number + 1 < len(groups):
            limits.append(groups[number + 1][0].start_ms - style.between_ms)
        shown_until = max(start + 1, min([wanted, *limits]))
        cues.append(Cue(start, shown_until, wrap_lines(text, style.max_chars, style.max_lines)))
    return tuple(cues)


def _ends_with(text: str, marks: str) -> bool:
    return bool(marks) and text.rstrip(CLOSING).endswith(tuple(marks))


def _key(text: str) -> str:
    return re.sub(r"[^\w$]", "", text).casefold()
