"""SRT and WebVTT, in and out."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Sequence
from itertools import pairwise
from typing import Final

from .model import Cue, Transcript, TranscriptError, Word
from .times import parse_time, srt_time, vtt_time

TIMING: Final[re.Pattern[str]] = re.compile(r"\s*([\d:.,]*:[\d.,]+)\s*-->\s*([\d:.,]*:[\d.,]+)(?:\s.*)?")
SRT_TAG: Final[re.Pattern[str]] = re.compile(r"</?(?:[biu]|font)(?:\s[^>]*)?>|\{\\[^}]*\}", re.IGNORECASE)
VTT_TAG: Final[re.Pattern[str]] = re.compile(r"<[^>]*>")
VTT_WORD_TIME: Final[re.Pattern[str]] = re.compile(r"<((?:\d+:)?\d\d:\d\d\.\d{3})>")
IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"(?!.*-->)[^\r\n]*\S[^\r\n]*")
VTT_NOT_CAPTIONS: Final[re.Pattern[str]] = re.compile(r"(?:NOTE|STYLE|REGION)(?:\s|$)")


def parse_srt(text: str) -> tuple[Cue, ...]:
    """The captions of an SRT file. Styling tags are left out."""
    cues: list[Cue] = []
    for first_line, block in _blocks(text, blank_may_hold_spaces=True):
        start, end, _, payload = _read_block(first_line, block)
        lines: tuple[str, ...] = _clean(SRT_TAG.sub("", line) for line in payload)
        if lines:
            cues.append(Cue(start, end, lines))
    return tuple(cues)


def parse_vtt(text: str) -> tuple[Cue, ...]:
    """The captions of a WebVTT file. Tags are left out and `&amp;` reads as `&`.

    Automatic captions that roll (each one repeats the line above it) come back with each line once.
    """
    return tuple(cue for cue, _ in _vtt_cues(text))


def parse_vtt_transcript(text: str) -> Transcript:
    """The captions of a WebVTT file, and the word times when it has them inside the lines."""
    words: list[Word] = []
    phrases: list[Cue] = []
    for cue, timed in _vtt_cues(text):
        phrases.append(cue)
        words += timed
    return Transcript(_end_at_next(words), tuple(phrases))


def srt_text(cues: Sequence[Cue]) -> str:
    """Captions as an SRT file."""
    check_cues(cues)
    return "\n".join(
        f"{number}\n{srt_time(cue.start_ms)} --> {srt_time(cue.end_ms)}\n{_joined(cue.lines)}\n"
        for number, cue in enumerate(cues, 1)
    )


def vtt_text(cues: Sequence[Cue]) -> str:
    """Captions as a WebVTT file, with `&`, `<` and `>` escaped."""
    check_cues(cues)
    blocks: list[str] = ["WEBVTT\n"]
    for cue in cues:
        name: str = "" if cue.identifier is None else f"{cue.identifier}\n"
        spoken: str = html.escape(_joined(cue.lines), quote=False)
        blocks.append(f"{name}{vtt_time(cue.start_ms)} --> {vtt_time(cue.end_ms)}\n{spoken}\n")
    return "\n".join(blocks)


def check_cues(cues: Sequence[Cue]) -> None:
    """Raises when captions would not play: none at all, an empty one, one with no length, or two at once."""
    if not cues:
        raise TranscriptError("there are no captions")
    shown_until: int = 0
    for number, cue in enumerate(cues, 1):
        if not _clean(cue.lines):
            raise TranscriptError(f"caption {number} is empty")
        if cue.end_ms <= cue.start_ms:
            raise TranscriptError(f"caption {number} ({cue.text!r}) ends at or before its start")
        if cue.start_ms < shown_until:
            raise TranscriptError(f"caption {number} ({cue.text!r}) starts before the one in front of it ends")
        if cue.identifier is not None and not IDENTIFIER.fullmatch(cue.identifier):
            raise TranscriptError(f"caption {number} has an identifier that would break the file")
        shown_until = cue.end_ms


def _blocks(text: str, *, blank_may_hold_spaces: bool) -> Iterable[tuple[int, list[str]]]:
    """Runs of lines between blank lines, each with the number of its first line.

    In WebVTT only an empty line ends a caption. Automatic captions use a line with one space inside one.
    """
    block: list[str] = []
    first_line: int = 1
    lines: list[str] = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for number, line in enumerate([*lines, ""], 1):
        if line.strip() if blank_may_hold_spaces else line:
            if not block:
                first_line = number
            block.append(line)
        elif block:
            yield first_line, block
            block = []


def _read_block(first_line: int, block: list[str]) -> tuple[int, int, str | None, list[str]]:
    """Start, end, identifier and the lines below the times."""
    at: int = 0 if TIMING.fullmatch(block[0]) else 1
    found: re.Match[str] | None = TIMING.fullmatch(block[at]) if at < len(block) else None
    if found is None:
        raise TranscriptError(f"line {first_line}: {block[0]!r} does not belong to a caption")
    payload: list[str] = block[at + 1 :]
    for number, line in enumerate(payload, first_line + at + 1):
        if TIMING.fullmatch(line):
            raise TranscriptError(f"line {number}: a caption starts here without an empty line before it")
    try:
        start, end = parse_time(found[1]), parse_time(found[2])
    except TranscriptError as error:
        raise TranscriptError(f"line {first_line + at}: {error}") from error
    if end < start:
        raise TranscriptError(f"line {first_line + at}: the caption ends before it starts")
    return start, end, block[0].strip() if at else None, payload


def _vtt_cues(text: str) -> Iterable[tuple[Cue, list[Word]]]:
    """Each caption with its new lines only, and the words that have times inside it."""
    blocks: list[tuple[int, list[str]]] = list(_blocks(text, blank_may_hold_spaces=False))
    if not blocks or blocks[0][0] != 1 or not re.match(r"WEBVTT(?:\s|$)", blocks[0][1][0]):
        raise TranscriptError("a WebVTT file starts with the line WEBVTT")
    rolling: bool = VTT_WORD_TIME.search(text) is not None
    above: tuple[str, ...] = ()
    for first_line, block in blocks[1:]:
        if VTT_NOT_CAPTIONS.match(block[0]):
            continue
        start, end, identifier, payload = _read_block(first_line, block)
        fresh: list[str] = [
            line for line in payload if not rolling or VTT_WORD_TIME.search(line) or _plain(line) not in above
        ]
        above = tuple(_plain(line) for line in payload)
        lines: tuple[str, ...] = _clean(_plain(line) for line in fresh)
        if lines:
            timed: list[Word] = [word for line in fresh for word in _timed_words(line, start, end)] if rolling else []
            yield Cue(start, end, lines, identifier), timed


def _timed_words(line: str, start: int, end: int) -> list[Word]:
    """The words of a line such as `one<00:00:01.200><c> two</c>`, each from its own time to the next."""
    parts: list[str] = VTT_WORD_TIME.split(line)
    times: list[int] = [start, *(parse_time(stamp) for stamp in parts[1::2]), end]
    words: list[Word] = []
    for number, part in enumerate(parts[::2]):
        words += spread_words(_plain(part), times[number], max(times[number], times[number + 1]))
    return words


def spread_words(text: str, start_ms: int, end_ms: int) -> tuple[Word, ...]:
    """The words of a text that has no word times, sharing the time between start and end by their length."""
    if end_ms < start_ms:
        raise TranscriptError("a text cannot end before it starts")
    spoken: list[str] = text.split()
    total: int = sum(len(word) + 1 for word in spoken)
    words: list[Word] = []
    said: int = 0
    for word in spoken:
        begins: int = start_ms + (end_ms - start_ms) * said // total
        said += len(word) + 1
        words.append(Word(word, begins, start_ms + (end_ms - start_ms) * said // total))
    return tuple(words)


def _end_at_next(words: Sequence[Word]) -> tuple[Word, ...]:
    """A rolling caption stays up while the next one starts, so its last word can run past the next word."""
    ends: list[int] = [min(word.end_ms, after.start_ms) for word, after in pairwise(words)]
    ends += [word.end_ms for word in words[-1:]]
    return tuple(Word(word.text, word.start_ms, max(word.start_ms, end)) for word, end in zip(words, ends, strict=True))


def _plain(line: str) -> str:
    return html.unescape(VTT_TAG.sub("", line)).replace("\u200e", "").replace("\u200f", "").strip()


def _clean(lines: Iterable[str]) -> tuple[str, ...]:
    spaced: list[str] = [" ".join(line.split()) for line in lines]
    return tuple(line for line in spaced if line)


def _joined(lines: Iterable[str]) -> str:
    return "\n".join(_clean(lines))
