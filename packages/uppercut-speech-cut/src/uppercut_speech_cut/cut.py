"""A cut: which frames of which recordings play, in order, and where any moment of a recording lands in the result.

Every edge is a whole frame, and times are worked out from the frames when they are needed. Nothing is added up in
seconds, so picture, sound and captions stay together however many pieces there are.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Final, TypeAlias

from uppercut_transcript import Cue, Word

SOUND_FPS: Final[Fraction] = Fraction(1000)
"""The frame rate of a cut without a picture: one frame each millisecond."""


class SpeechCutError(Exception):
    """A cut that cannot be planned or made."""


@dataclass(frozen=True)
class Piece:
    """Frames of one recording, from `start` up to but not including `end`."""

    source: str
    start: int
    end: int

    @property
    def frames(self) -> int:
        """How many frames play."""
        return self.end - self.start


@dataclass(frozen=True)
class Gap:
    """Silence, and black when there is a picture."""

    frames: int


Part: TypeAlias = Piece | Gap


@dataclass(frozen=True)
class Cut:
    """The pieces and gaps that play one after the other."""

    fps: Fraction
    parts: tuple[Part, ...]

    def __post_init__(self) -> None:
        if self.fps <= 0:
            raise SpeechCutError("a cut needs a frame rate above 0")
        if any(part.frames <= 0 or (isinstance(part, Piece) and part.start < 0) for part in self.parts):
            raise SpeechCutError("every piece and gap needs at least one frame, from frame 0 on")

    @property
    def frames(self) -> int:
        """How many frames the result has."""
        return sum(part.frames for part in self.parts)

    @property
    def duration_ms(self) -> int:
        """How long the result is."""
        return frame_ms(self.frames, self.fps)

    def placed(self) -> Iterator[tuple[int, Part]]:
        """Every part, with the frame of the result it starts on."""
        at: int = 0
        for part in self.parts:
            yield at, part
            at += part.frames


@dataclass(frozen=True)
class Chapter:
    """The start of a part of the video, and what it is called."""

    start_ms: int
    title: str


@dataclass(frozen=True)
class Placed:
    """A whole take that starts at a set time."""

    source: str
    length_ms: int
    start_ms: int


@dataclass(frozen=True)
class _Span:
    """Where a stretch of a recording plays: from `first` to `last` in the recording, `shift` later in the result."""

    first_ms: int
    last_ms: int
    shift_ms: int


def frame_ms(frames: int, fps: Fraction) -> int:
    """The time of a frame, in milliseconds."""
    return _round(frames * 1000 / fps)


def refuse_to_overwrite(out: Path, made_of: Iterable[Path]) -> None:
    """Raises when `out` is one of the files that something is made of, under any name that leads to it."""
    for path in made_of:
        # A disk that ignores case has one file under two names, which only the disk itself knows.
        if path.resolve() == out.resolve() or (out.exists() and path.exists() and out.samefile(path)):
            raise SpeechCutError(f"{out} is one of the files it is made of, and would be lost")


def join_cuts(cuts: Sequence[Cut | Gap]) -> Cut:
    """Cuts of several recordings, and gaps between them, as one."""
    rates: set[Fraction] = {cut.fps for cut in cuts if isinstance(cut, Cut)}
    if len(rates) != 1:
        raise SpeechCutError("only cuts with the same frame rate can be joined")
    parts: list[Part] = []
    for cut in cuts:
        parts += [cut] if isinstance(cut, Gap) else cut.parts
    return Cut(rates.pop(), tuple(parts))


def in_a_row(
    takes: Mapping[str, int], fps: Fraction = SOUND_FPS, *, lead_ms: int = 0, gap_ms: int = 0, tail_ms: int = 0
) -> Cut:
    """Whole takes one after the other, given as name and length, with silence before, between and after them."""
    parts: list[Part] = []
    for number, (name, length_ms) in enumerate(takes.items()):
        _add_gap(parts, _frames(gap_ms if number else lead_ms, fps))
        parts.append(Piece(name, 0, _frames_to_hold(length_ms, fps)))
    _add_gap(parts, _frames(tail_ms, fps))
    return Cut(fps, tuple(parts))


def at_times(takes: Sequence[Placed], fps: Fraction = SOUND_FPS, *, until_ms: int | None = None) -> Cut:
    """Whole takes, each at its own time, such as the start of its scene. Raises when one would talk over the next."""
    parts: list[Part] = []
    now: int = 0
    for take in sorted(takes, key=lambda take: take.start_ms):
        start: int = _frames(take.start_ms, fps)
        if start < now:
            early: int = frame_ms(now - start, fps)
            raise SpeechCutError(f"{take.source} starts {early} ms before the take in front of it ends")
        _add_gap(parts, start - now)
        length: int = _frames_to_hold(take.length_ms, fps)
        parts.append(Piece(take.source, 0, length))
        now = start + length
    if until_ms is not None:
        end: int = _frames(until_ms, fps)
        if end < now:
            raise SpeechCutError(f"the takes run {frame_ms(now - end, fps)} ms past the end")
        _add_gap(parts, end - now)
    return Cut(fps, tuple(parts))


def cut_words(cut: Cut, words: Sequence[Word], source: str = "talk") -> tuple[Word, ...]:
    """The words that are still heard, at their time in the result.

    A word stays when its middle does. Recognisers set word edges up to a third of a second off, so a word that seems to
    reach over a cut is shortened, not lost.
    """
    spans: list[_Span] = _spans(cut, source)
    kept: list[Word] = []
    for word in words:
        middle: float = (word.start_ms + word.end_ms) / 2
        span: _Span | None = next((span for span in spans if span.first_ms <= middle < span.last_ms), None)
        if span is not None:
            kept.append(_moved(word, span))
    return tuple(sorted(kept, key=lambda word: word.start_ms))


def nearest_words(cut: Cut, words: Sequence[Word], source: str) -> tuple[Word, ...]:
    """Words that are known to be in the cut, whatever their times say, each moved with the piece it is nearest to."""
    spans: list[_Span] = _spans(cut, source)
    moved: list[Word] = [_moved(word, min(spans, key=lambda span: _distance(span, word))) for word in words]
    return tuple(sorted(moved, key=lambda word: word.start_ms))


def cut_cues(cut: Cut, cues: Sequence[Cue], source: str = "talk") -> tuple[Cue, ...]:
    """Captions at their time in the result, for a recording that has no word times.

    A caption stays, with all of its text, when at least half of its time does. With word times, make new captions from
    `cut_words` instead.
    """
    kept: list[Cue] = []
    for cue in cues:
        spans: list[_Span] = _parts_of(cut, source, cue.start_ms, cue.end_ms)
        shown: int = sum(span.last_ms - span.first_ms for span in spans)
        if spans and 2 * shown >= cue.end_ms - cue.start_ms:
            start: int = min(span.first_ms + span.shift_ms for span in spans)
            end: int = max(span.last_ms + span.shift_ms for span in spans)
            kept.append(Cue(start, end, cue.lines, cue.identifier))
    return tuple(sorted(kept, key=lambda cue: cue.start_ms))


def cut_chapters(cut: Cut, chapters: Sequence[Chapter], source: str = "talk") -> tuple[Chapter, ...]:
    """Chapters at their time in the result.

    A chapter starts at the first moment of it that is still there. One that was cut out completely is gone.
    """
    kept: list[Chapter] = []
    for number, chapter in enumerate(chapters):
        end: int | None = chapters[number + 1].start_ms if number + 1 < len(chapters) else None
        spans: list[_Span] = _parts_of(cut, source, chapter.start_ms, end)
        if spans:
            kept.append(Chapter(min(span.first_ms + span.shift_ms for span in spans), chapter.title))
    return tuple(sorted(kept, key=lambda chapter: chapter.start_ms))


def chapter_list(chapters: Sequence[Chapter], duration_ms: int) -> str:
    """Chapters the way YouTube reads them from a description: `0:00 Title`, one on each line.

    Raises when YouTube would ignore the list: it wants three or more, the first at 0:00, each at least ten seconds.
    """
    if len(chapters) < 3 or chapters[0].start_ms >= 1000:
        raise SpeechCutError("YouTube needs at least three chapters, with the first one at 0:00")
    ends: list[int] = [*(chapter.start_ms for chapter in chapters[1:]), duration_ms]
    short: list[str] = [
        chapter.title
        for chapter, end in zip(chapters, ends, strict=True)
        if end // 1000 - chapter.start_ms // 1000 < 10
    ]
    if short:
        raise SpeechCutError(f"chapters shorter than ten seconds: {', '.join(short)}")
    return "".join(f"{_chapter_time(chapter.start_ms)} {chapter.title}\n" for chapter in chapters)


def _spans(cut: Cut, source: str) -> list[_Span]:
    spans: list[_Span] = []
    for at, part in cut.placed():
        if isinstance(part, Piece) and part.source == source:
            first: int = frame_ms(part.start, cut.fps)
            spans.append(_Span(first, frame_ms(part.end, cut.fps), frame_ms(at, cut.fps) - first))
    return spans


def _parts_of(cut: Cut, source: str, start_ms: int, end_ms: int | None) -> list[_Span]:
    """What is left of the stretch between two moments of a recording."""
    found: list[_Span] = []
    for span in _spans(cut, source):
        first: int = max(start_ms, span.first_ms)
        last: int = span.last_ms if end_ms is None else min(end_ms, span.last_ms)
        if first < last:
            found.append(_Span(first, last, span.shift_ms))
    return found


def _distance(span: _Span, word: Word) -> int:
    """How far a word is from a span. Below zero when they overlap, by how much they do."""
    return max(span.first_ms, word.start_ms) - min(span.last_ms, word.end_ms)


def _moved(word: Word, span: _Span) -> Word:
    start: int = min(max(word.start_ms, span.first_ms), span.last_ms)
    end: int = max(min(word.end_ms, span.last_ms), start)
    return Word(word.text, start + span.shift_ms, end + span.shift_ms, word.probability)


def _add_gap(parts: list[Part], frames: int) -> None:
    if frames > 0:
        parts.append(Gap(frames))


def _frames(ms: int, fps: Fraction) -> int:
    return _round(ms * fps / 1000)


def _frames_to_hold(ms: int, fps: Fraction) -> int:
    """Enough frames for all of a take. What the take does not fill is silent."""
    return max(1, -(-(ms * fps) // 1000))


def _round(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _chapter_time(ms: int) -> str:
    seconds: int = ms // 1000
    if seconds < 3600:
        return f"{seconds // 60}:{seconds % 60:02d}"
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
