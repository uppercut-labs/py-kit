"""Transcripts and captions on disk, by file ending."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from .captions import parse_srt, parse_vtt, parse_vtt_transcript, srt_text, vtt_text
from .model import Cue, Transcript, TranscriptError, Word
from .words import parse_transcript, to_json


def read_transcript(path: Path) -> Transcript:
    """The words of a `.json` file, or the captions (and word times, if any) of a `.srt` or `.vtt` file."""
    text: str = _read(path)
    try:
        if path.suffix.lower() == ".srt":
            return Transcript((), parse_srt(text))
        if path.suffix.lower() == ".vtt":
            return parse_vtt_transcript(text)
        value: object = json.loads(text)
        return parse_transcript(value)
    except TranscriptError as error:
        raise TranscriptError(f"{path}: {error}") from error
    except (ValueError, RecursionError) as error:
        raise TranscriptError(f"{path}: not JSON: {error}") from error


def read_captions(path: Path) -> tuple[Cue, ...]:
    """The captions of a `.srt` or `.vtt` file."""
    if path.suffix.lower() not in (".srt", ".vtt"):
        raise TranscriptError(f"{path}: captions are read from .srt and .vtt files")
    try:
        return (parse_srt if path.suffix.lower() == ".srt" else parse_vtt)(_read(path))
    except TranscriptError as error:
        raise TranscriptError(f"{path}: {error}") from error


def write_captions(path: Path, cues: Sequence[Cue]) -> None:
    """Writes a `.srt` or `.vtt` file, whichever the path ends in. Nothing is written when the captions are wrong."""
    if path.suffix.lower() not in (".srt", ".vtt"):
        raise TranscriptError(f"{path}: captions are written to .srt and .vtt files")
    text: str = (srt_text if path.suffix.lower() == ".srt" else vtt_text)(cues)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_words(path: Path, words: Sequence[Word]) -> None:
    """Writes words as a JSON list of `text`, `start` and `end`, in seconds."""
    rows: str = ",\n".join(" " + json.dumps(row, ensure_ascii=False) for row in to_json(words))
    path.write_text(f"[\n{rows}\n]\n", encoding="utf-8", newline="\n")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise TranscriptError(f"{path}: not UTF-8 text") from error
