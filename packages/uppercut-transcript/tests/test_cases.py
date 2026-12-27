"""The Python reader against the cases that the TypeScript reader is held to as well."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final, TypedDict, cast

import pytest
from uppercut_transcript import (
    Cue,
    Transcript,
    TranscriptError,
    parse_srt,
    parse_time,
    parse_transcript,
    parse_vtt,
    srt_text,
    srt_time,
    to_ms,
    vtt_text,
    vtt_time,
)

CASES: Final[Path] = Path(__file__).resolve().parent / "cases"


class SecondsCase(TypedDict):
    seconds: float
    ms: int


class PrintedCase(TypedDict):
    ms: int
    srt: str
    vtt: str


class ParsedCase(TypedDict):
    text: str
    ms: int


class TimesFile(TypedDict):
    seconds: list[SecondsCase]
    refusedSeconds: list[float]
    printed: list[PrintedCase]
    parsed: list[ParsedCase]
    refusedTexts: list[str]


class AcceptedCase(TypedDict):
    name: str
    input: object
    words: list[list[object]]
    phrases: list[list[object]]


class RefusedInput(TypedDict):
    name: str
    input: object
    says: str


class TranscriptsFile(TypedDict):
    accepted: list[AcceptedCase]
    refused: list[RefusedInput]


class CueRow(TypedDict, total=False):
    start: int
    end: int
    lines: list[str]
    identifier: str


class ReadCase(TypedDict):
    name: str
    text: str
    cues: list[CueRow]


class RefusedText(TypedDict):
    name: str
    text: str
    says: str


class RefusedCues(TypedDict):
    name: str
    cues: list[CueRow]
    says: str


class WrittenCase(TypedDict):
    cues: list[CueRow]
    srt: str
    vtt: str


class CaptionsFile(TypedDict):
    srt: list[ReadCase]
    vtt: list[ReadCase]
    refusedSrt: list[RefusedText]
    refusedVtt: list[RefusedText]
    written: WrittenCase
    refusedCues: list[RefusedCues]


def read_cases(name: str) -> object:
    decoded: object = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))
    return decoded


# The files are this package's own fixtures, so their shape is taken as written.
TIMES: Final[TimesFile] = cast(TimesFile, read_cases("times"))
TRANSCRIPTS: Final[TranscriptsFile] = cast(TranscriptsFile, read_cases("transcripts"))
CAPTIONS: Final[CaptionsFile] = cast(CaptionsFile, read_cases("captions"))


def to_cues(rows: list[CueRow]) -> tuple[Cue, ...]:
    return tuple(Cue(row["start"], row["end"], tuple(row["lines"]), row.get("identifier")) for row in rows)


def name_of(case: AcceptedCase | RefusedInput | ReadCase | RefusedText | RefusedCues) -> str:
    return case["name"]


@pytest.mark.parametrize("case", TIMES["seconds"])
def test_seconds_become_whole_milliseconds(case: SecondsCase) -> None:
    assert to_ms(case["seconds"]) == case["ms"]


@pytest.mark.parametrize("seconds", [*TIMES["refusedSeconds"], float("nan"), float("inf")])
def test_refuses_seconds_that_are_no_time(seconds: float) -> None:
    with pytest.raises(TranscriptError):
        to_ms(seconds)


@pytest.mark.parametrize("case", TIMES["printed"])
def test_prints_and_reads_back(case: PrintedCase) -> None:
    assert (srt_time(case["ms"]), vtt_time(case["ms"])) == (case["srt"], case["vtt"])
    assert parse_time(case["srt"]) == parse_time(case["vtt"]) == case["ms"]


@pytest.mark.parametrize("case", TIMES["parsed"])
def test_reads_short_times(case: ParsedCase) -> None:
    assert parse_time(case["text"]) == case["ms"]


@pytest.mark.parametrize("text", TIMES["refusedTexts"])
def test_refuses_texts_that_are_no_time(text: str) -> None:
    with pytest.raises(TranscriptError):
        parse_time(text)


@pytest.mark.parametrize("case", TRANSCRIPTS["accepted"], ids=name_of)
def test_reads_every_shape_of_word_json(case: AcceptedCase) -> None:
    found: Transcript = parse_transcript(case["input"])
    assert [[w.text, w.start_ms, w.end_ms, w.probability] for w in found.words] == case["words"]
    assert [[cue.text, cue.start_ms, cue.end_ms] for cue in found.phrases] == case["phrases"]


@pytest.mark.parametrize("case", TRANSCRIPTS["refused"], ids=name_of)
def test_refuses_word_json_it_would_misread(case: RefusedInput) -> None:
    with pytest.raises(TranscriptError) as caught:
        parse_transcript(case["input"])
    assert case["says"] in str(caught.value)


@pytest.mark.parametrize("case", CAPTIONS["srt"], ids=name_of)
def test_reads_srt(case: ReadCase) -> None:
    assert parse_srt(case["text"]) == to_cues(case["cues"])


@pytest.mark.parametrize("case", CAPTIONS["vtt"], ids=name_of)
def test_reads_vtt(case: ReadCase) -> None:
    assert parse_vtt(case["text"]) == to_cues(case["cues"])


@pytest.mark.parametrize("case", CAPTIONS["refusedSrt"], ids=name_of)
def test_refuses_broken_srt(case: RefusedText) -> None:
    with pytest.raises(TranscriptError) as caught:
        parse_srt(case["text"])
    assert case["says"] in str(caught.value)


@pytest.mark.parametrize("case", CAPTIONS["refusedVtt"], ids=name_of)
def test_refuses_broken_vtt(case: RefusedText) -> None:
    with pytest.raises(TranscriptError) as caught:
        parse_vtt(case["text"])
    assert case["says"] in str(caught.value)


def test_writes_the_agreed_text() -> None:
    cues: tuple[Cue, ...] = to_cues(CAPTIONS["written"]["cues"])
    assert srt_text(cues) == CAPTIONS["written"]["srt"]
    assert vtt_text(cues) == CAPTIONS["written"]["vtt"]


@pytest.mark.parametrize("case", CAPTIONS["refusedCues"], ids=name_of)
def test_refuses_captions_that_would_not_play(case: RefusedCues) -> None:
    for write in (srt_text, vtt_text):
        with pytest.raises(TranscriptError) as caught:
            write(to_cues(case["cues"]))
        assert case["says"] in str(caught.value)
