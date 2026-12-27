"""The transcript command."""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .captions import check_cues
from .files import read_captions, read_transcript, write_captions, write_words
from .grouping import DEFAULT_STYLE, CaptionStyle, group_words, replace_words, too_fast
from .model import Cue, Transcript, TranscriptError, Word
from .times import srt_time, to_ms

EPILOG: Final[str] = (
    "Exit code 0 is fine, 1 means the captions have a problem, 2 means a file could not be read or written."
)


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    command: str = ""
    source: Path = Path()
    targets: list[Path] = field(default_factory=list)
    max_chars: int = DEFAULT_STYLE.max_chars
    max_lines: int = DEFAULT_STYLE.max_lines
    max_words: int | None = None
    max_seconds: float = DEFAULT_STYLE.max_ms / 1000
    gap: float = DEFAULT_STYLE.gap_ms / 1000
    min_seconds: float = 0
    max_cps: float | None = None
    fix: list[str] = field(default_factory=list)


def show_any_text() -> None:
    """A word that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs the command and returns its exit code."""
    options: Options = _parser().parse_args(arguments, namespace=Options())
    show_any_text()
    try:
        if options.command == "check":
            return _check(options)
        return _captions(options)
    except (TranscriptError, OSError) as error:
        print(f"transcript: {error}", file=sys.stderr)
        return 2


def _captions(options: Options) -> int:
    style: CaptionStyle = CaptionStyle(
        max_chars=options.max_chars,
        max_lines=options.max_lines,
        max_words=options.max_words,
        max_ms=to_ms(options.max_seconds),
        gap_ms=to_ms(options.gap),
        min_ms=to_ms(options.min_seconds),
        max_cps=options.max_cps,
    )
    transcript: Transcript = read_transcript(options.source)
    words: tuple[Word, ...] = replace_words(transcript.words, [_fix(text) for text in options.fix])
    if not words and options.fix:
        raise TranscriptError(f"{options.source}: --fix needs word times, and the file has none")
    cues: tuple[Cue, ...] = group_words(words, style) if words else transcript.phrases
    for target in options.targets:
        if target.suffix.lower() == ".json":
            if not words:
                raise TranscriptError(f"{options.source}: no word times to write to {target}")
            write_words(target, words)
        else:
            write_captions(target, cues)
        print(target)
    return 0


def _check(options: Options) -> int:
    try:
        cues: tuple[Cue, ...] = read_captions(options.source)
        check_cues(cues)
    except TranscriptError as error:
        print(error)
        return 1
    fast: tuple[Cue, ...] = () if options.max_cps is None else too_fast(cues, options.max_cps)
    for cue in fast:
        speed: float = len(cue.text) * 1000 / (cue.end_ms - cue.start_ms)
        print(f"{srt_time(cue.start_ms)} {speed:.0f} characters a second: {cue.text}")
    if not fast:
        print(f"{options.source}: {len(cues)} captions, up to {srt_time(cues[-1].end_ms)}")
    return 1 if fast else 0


def _fix(text: str) -> tuple[str, str]:
    heard, equals, write = text.partition("=")
    if not equals or not heard.strip():
        raise TranscriptError(f"--fix {text!r} must look like 'heard words=right words'")
    return heard, write


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="transcript", description="Captions from timed words, and checks on caption files.", epilog=EPILOG
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)

    make: argparse.ArgumentParser = commands.add_parser(
        "write",
        help="write .srt, .vtt or word .json files",
        description="Reads any transcript and writes the targets.",
        argument_default=argparse.SUPPRESS,
    )
    make.add_argument("source", type=Path, help="word times (.json), or captions (.srt, .vtt)")
    make.add_argument("targets", type=Path, nargs="+", help="files to write: .srt, .vtt or .json")
    make.add_argument("--max-chars", type=int, help="widest line (42)")
    make.add_argument("--max-lines", type=int, help="most lines in a caption (2)")
    make.add_argument("--max-words", type=int, help="most words in a caption")
    make.add_argument("--max-seconds", type=float, help="longest caption (7)")
    make.add_argument("--gap", type=float, metavar="SECONDS", help="a longer pause starts a new caption (0.35)")
    make.add_argument("--min-seconds", type=float, help="shortest caption, where the next one leaves room")
    make.add_argument("--max-cps", type=float, help="reading speed: stay up longer rather than pass it")
    make.add_argument("--fix", action="append", metavar="'HEARD=RIGHT'", help="put a misheard phrase right")

    check: argparse.ArgumentParser = commands.add_parser(
        "check",
        help="check a .srt or .vtt file",
        description="Checks the times, the order and the reading speed.",
        argument_default=argparse.SUPPRESS,
    )
    check.add_argument("source", type=Path)
    check.add_argument("--max-cps", type=float, help="also fail captions faster than this")
    return parser
