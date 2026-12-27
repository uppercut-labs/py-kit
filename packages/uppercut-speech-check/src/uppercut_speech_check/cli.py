"""The speech-check command."""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

from uppercut_transcript import Transcript, TranscriptError, read_transcript

from .check import DEFAULT_LIMITS, Limits, SpeechReport, check_speech, failing
from .compare import Difference, LineResult
from .files import read_same_as, read_script
from .levels import Levels, SpeechCheckError, read_levels

EPILOG: Final[str] = (
    "Exit code 0 means the recording says the script, 1 that something is wrong with it, 2 that the check could not run."
)


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    script: Path = Path()
    words: Path = Path()
    audio: Path | None = None
    same_as: Path | None = None
    name: list[str] = field(default_factory=list)
    max_error_rate: float = DEFAULT_LIMITS.max_error_rate
    allow_contractions: bool = False
    silence_db: float = DEFAULT_LIMITS.silence_db
    max_pause: float = DEFAULT_LIMITS.max_pause_ms / 1000
    pace: tuple[float, float] = DEFAULT_LIMITS.pace_wpm
    json: Path | None = None


def show_any_text() -> None:
    """A word that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs the command and returns its exit code."""
    options: Options = _parser().parse_args(arguments, namespace=Options())
    show_any_text()
    try:
        limits: Limits = Limits(
            max_error_rate=options.max_error_rate,
            allowed=frozenset({"contraction"}) if options.allow_contractions else frozenset(),
            silence_db=options.silence_db,
            max_pause_ms=round(options.max_pause * 1000),
            pace_wpm=options.pace,
        )
        heard: Transcript = read_transcript(options.words)
        if heard.phrases and not heard.words:
            raise SpeechCheckError(f"{options.words} has no word times")
        levels: Levels | None = None if options.audio is None else read_levels(options.audio)
        same_as: dict[str, str] | None = None if options.same_as is None else read_same_as(options.same_as)
        report: SpeechReport = check_speech(
            read_script(options.script), heard.words, levels, names=options.name, same_as=same_as, limits=limits
        )
        if options.json is not None:
            text: str = json.dumps({"passed": report.passed} | asdict(report), indent=1, ensure_ascii=False)
            options.json.write_text(text + "\n", encoding="utf-8")
    except (SpeechCheckError, TranscriptError, OSError) as error:
        print(f"speech-check: {error}", file=sys.stderr)
        return 2
    _show(report, limits)
    return 0 if report.passed else 1


def _show(report: SpeechReport, limits: Limits) -> None:
    for result in report.lines:
        counted: tuple[Difference, ...] = failing(result, limits)
        if result in report.failed:
            print(f"FAIL {result.line.identifier}: {result.line.text}")
        for difference in result.differences:
            mark: str = "  " if result in report.failed and difference in counted else "  note, "
            print(f"{mark}{_clock(difference.start_ms)} {_say(difference)}" + _where(result, report))
    for problem in report.sound:
        print(f"FAIL sound {_clock(problem.at_ms)} {problem.kind}: {problem.detail}")
    pace: str = "" if report.pace_wpm is None else f", {report.pace_wpm:.0f} words a minute"
    again: str = ",".join(result.line.identifier for result in report.failed)
    print(f"{len(report.lines)} lines, {len(report.failed)} failed" + (f" ({again})" if again else "") + pace)


def _where(result: LineResult, report: SpeechReport) -> str:
    return "" if result in report.failed else f" (line {result.line.identifier})"


def _say(difference: Difference) -> str:
    if difference.kind in ("missing",):
        return f'missing "{difference.expected}"'
    if difference.kind in ("repeated", "extra"):
        return f'{difference.kind} "{difference.heard}"'
    return f'{difference.kind}: "{difference.heard}" instead of "{difference.expected}"'


def _clock(ms: int) -> str:
    return f"{ms // 60_000}:{ms % 60_000 / 1000:04.1f}"


def _pace(text: str) -> tuple[float, float]:
    slowest, _, fastest = text.partition("-")
    try:
        return float(slowest), float(fastest)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} must look like 120-200") from error


def _seconds(text: str) -> float:
    try:
        seconds: float = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from error
    if not 0 <= seconds < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds")
    return seconds


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="speech-check", description="Compares what a recogniser heard with the script.", epilog=EPILOG
    )
    parser.add_argument("script", type=Path, help="the script: one line of text for each part, or .json")
    parser.add_argument("words", type=Path, help="what a recogniser heard, with word times (.json or .vtt)")
    parser.add_argument("--audio", type=Path, help="the recording, to check the sound as well")
    parser.add_argument("--same-as", type=Path, metavar="JSON", help="spellings that count as the right word")
    parser.add_argument("--name", action="append", help="a name that must come out right (capitalised ones are found)")
    parser.add_argument("--max-error-rate", type=float, metavar="SHARE", help="wrong words a line may have (0)")
    parser.add_argument("--allow-contractions", action="store_true", help='"it\'s" for "it is" is fine')
    parser.add_argument("--silence-db", type=float, metavar="DB", help="quieter than this is silence (-45)")
    parser.add_argument("--max-pause", type=_seconds, metavar="SECONDS", help="longest pause inside the recording (2)")
    parser.add_argument("--pace", type=_pace, metavar="SLOWEST-FASTEST", help="words a minute (120-200)")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the whole report as JSON")
    return parser
