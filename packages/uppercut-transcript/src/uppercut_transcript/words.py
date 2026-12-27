"""Word times out of the JSON that speech recognisers and video tools write."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from typing import Final

from .model import Cue, Transcript, TranscriptError, Word
from .times import to_ms

TEXT_KEYS: Final[tuple[str, ...]] = ("text", "word", "w")
START_KEYS: Final[tuple[str, ...]] = ("start", "s")
END_KEYS: Final[tuple[str, ...]] = ("end", "e")
PROBABILITY_KEYS: Final[tuple[str, ...]] = ("probability", "p")
PHRASE_LISTS: Final[tuple[str, ...]] = ("segments", "beats")
WORD_LISTS: Final[tuple[str, ...]] = ("words", "word_timestamps")

# A piece that recognisers split off the word before it, by what that word must end with.
SPLIT_PIECES: Final[tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]] = (
    (re.compile(r"[.,:]\d"), re.compile(r"\d$")),  # "$1" ".93", "$50" ",000", "4" ":30"
    (re.compile(r"%"), re.compile(r"\d$")),  # "50" "%"
    (re.compile(r"[-.'’]\w"), re.compile(r"\w$")),  # "one" "-time", "agents" ".workers", "Sony" "'s"
)
SPLIT_GAP_MS: Final[int] = 300


def parse_transcript(value: object) -> Transcript:
    """Decoded JSON as a transcript.

    A word may be an object (`text`, `word` or `w` with `start` and `end`, `s` and `e`, or `start_ms` and `end_ms`) or a
    list (`[start, end, word, probability]` or `[word, start, end]`). The words may be the whole value, under `words` or
    `word_timestamps`, or inside the entries of `segments` or `beats`. Split pieces of a word are joined.
    """
    if isinstance(value, Mapping):
        return _from_object(value)
    if isinstance(value, list):
        if value and isinstance(value[0], Mapping) and "words" in value[0]:
            return _from_phrases(value, "the list")
        return Transcript(_words(value, "the list"))
    raise TranscriptError("a transcript is a JSON object or list")


def to_json(words: Iterable[Word]) -> list[dict[str, str | float]]:
    """Words as `[{"text", "start", "end"}]` in seconds, the list that caption pages and video tools read."""
    rows: list[dict[str, str | float]] = []
    for word in words:
        row: dict[str, str | float] = {
            "text": word.text,
            "start": word.start_ms / 1000,
            "end": word.end_ms / 1000,
        }
        if word.probability is not None:
            row["probability"] = word.probability
        rows.append(row)
    return rows


def _from_object(value: Mapping[object, object]) -> Transcript:
    phrases: Transcript | None = None
    for key in PHRASE_LISTS:
        if isinstance(value.get(key), list):
            phrases = _from_phrases(value[key], key)
            break
    if phrases is not None and phrases.words:
        return phrases
    for key in WORD_LISTS:
        if isinstance(value.get(key), list):
            return Transcript(_words(value[key], key), phrases.phrases if phrases else ())
    if phrases is None:
        raise TranscriptError(f"no words found: expected one of {', '.join(PHRASE_LISTS + WORD_LISTS)}")
    return phrases


def _from_phrases(value: object, where: str) -> Transcript:
    if not isinstance(value, list):
        raise TranscriptError(f"{where} must be a list")
    words: list[Word] = []
    phrases: list[Cue] = []
    wordless: str | None = None
    for number, entry in enumerate(value):
        place: str = f"{where}[{number}]"
        if not isinstance(entry, Mapping):
            raise TranscriptError(f"{place} must be an object")
        if "text" not in entry and "words" not in entry:
            raise TranscriptError(f"{place} has neither text nor words")
        own: tuple[Word, ...] = _words(entry.get("words") or [], f"{place}.words")
        written: object = entry.get("text")
        text: str = " ".join(written.split() if isinstance(written, str) else (word.text for word in own))
        if not text:
            continue
        if not own:
            wordless = wordless or place
        words += own
        start, end = _times(entry, place)
        phrases.append(Cue(start, end, (text,)))
    if words and wordless is not None:
        raise TranscriptError(f"{wordless} has text but no word times, although other parts have them")
    _refuse_backwards(words, where)
    return Transcript(tuple(words), tuple(phrases))


def _words(value: object, where: str) -> tuple[Word, ...]:
    if not isinstance(value, list):
        raise TranscriptError(f"{where} must be a list")
    raw: list[Word] = [_word(entry, f"{where}[{number}]") for number, entry in enumerate(value)]
    words: list[Word] = _join_split([word for word in raw if word.text.strip()])
    _refuse_backwards(words, where)
    return tuple(words)


def _word(entry: object, place: str) -> Word:
    fields: Mapping[object, object]
    if isinstance(entry, Mapping):
        fields = entry
    elif isinstance(entry, list) and len(entry) >= 3 and isinstance(entry[0], str):
        fields = {"text": entry[0], "start": entry[1], "end": entry[2]}
    elif isinstance(entry, list) and len(entry) >= 3:
        fields = {"start": entry[0], "end": entry[1], "text": entry[2], "p": entry[3] if len(entry) > 3 else None}
    else:
        raise TranscriptError(f"{place} is not a word with a start and an end")
    text: object = _first(fields, TEXT_KEYS)
    if not isinstance(text, str):
        raise TranscriptError(f"{place} has no text")
    start, end = _times(fields, place)
    probability: object = _first(fields, PROBABILITY_KEYS)
    return Word(text, start, end, None if probability is None else _number(probability, f"{place} probability"))


def _times(fields: Mapping[object, object], place: str) -> tuple[int, int]:
    in_ms: bool = "start_ms" in fields
    start: object = fields["start_ms"] if in_ms else _first(fields, START_KEYS)
    end: object = fields.get("end_ms") if in_ms else _first(fields, END_KEYS)
    scale: int = 1000 if in_ms else 1
    try:
        times: tuple[int, int] = (
            to_ms(_number(start, f"{place} start") / scale),
            to_ms(_number(end, f"{place} end") / scale),
        )
    except TranscriptError as error:
        raise TranscriptError(f"{place}: {error}") from error
    if times[1] < times[0]:
        raise TranscriptError(f"{place} ends before it starts")
    return times


def _first(fields: Mapping[object, object], keys: Sequence[str]) -> object:
    return next((fields[key] for key in keys if key in fields), None)


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TranscriptError(f"{what} must be a number")
    try:
        return float(value)
    except OverflowError as error:
        raise TranscriptError(f"{what} is too large") from error


def _join_split(raw: Sequence[Word]) -> list[Word]:
    """Joins the pieces of a split word. Recognisers that write " word" mark a piece by leaving the space out."""
    marks_spaces: bool = any(word.text[0].isspace() for word in raw)
    words: list[Word] = []
    for piece in raw:
        text: str = " ".join(piece.text.split())
        if words and (not piece.text[0].isspace() if marks_spaces else _is_split_piece(words[-1], piece, text)):
            before: Word = words[-1]
            known: list[float] = [p for p in (before.probability, piece.probability) if p is not None]
            end: int = max(before.end_ms, piece.end_ms)
            words[-1] = Word(before.text + text, before.start_ms, end, min(known, default=None))
        else:
            words.append(Word(text, piece.start_ms, piece.end_ms, piece.probability))
    return words


def _is_split_piece(before: Word, piece: Word, text: str) -> bool:
    if piece.start_ms - before.end_ms >= SPLIT_GAP_MS:
        return False
    return any(head.match(text) and tail.search(before.text) for head, tail in SPLIT_PIECES)


def _refuse_backwards(words: Sequence[Word], where: str) -> None:
    for before, word in pairwise(words):
        if word.start_ms < before.start_ms:
            raise TranscriptError(f"{where}: {word.text!r} starts before the word in front of it, {before.text!r}")
