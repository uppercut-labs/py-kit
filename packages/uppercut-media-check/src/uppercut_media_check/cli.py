"""The media-check command."""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal

from .facts import Media, MediaError
from .judge import Expected, Report, check
from .measure import SHORTEST_SILENCE_SECONDS, SILENCE_DB, Damaged, Span

NTSC: Final[Fraction] = Fraction(1000, 1001)


class Arguments(argparse.Namespace):
    """The command line, parsed."""

    files: list[Path]
    size: tuple[int, int] | None
    fps: Fraction | None
    frames: int | None
    duration: float | None
    tolerance: float
    video_codec: str | None
    pix_fmt: str | None
    color: str | None
    audio: Literal["any", "required", "none"]
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None
    faststart: bool
    loudness: float | None
    loudness_tolerance: float
    true_peak: float | None
    max_black: float | None
    max_still: float | None
    max_silence: float | None
    max_end_gap: float | None
    allow_black: tuple[Span, ...]
    allow_still: tuple[Span, ...]
    allow_silence: tuple[Span, ...]
    silence_db: float
    timeout: float | None
    json: Path | None


def parse_size(text: str) -> tuple[int, int]:
    """1920x1080"""
    width, cross, height = text.lower().partition("x")
    if not cross or not width.isdigit() or not height.isdigit():
        raise argparse.ArgumentTypeError(f"{text!r} is not a size such as 1920x1080")
    return int(width), int(height)


def parse_rate(text: str) -> Fraction:
    """60, 59.94 or 60000/1001. The rounded NTSC rates mean the exact ones."""
    try:
        rate: Fraction = Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a frame rate such as 60, 59.94 or 60000/1001") from error
    if rate <= 0:
        raise argparse.ArgumentTypeError("a frame rate is more than 0")
    exact: Fraction = math.ceil(rate) * NTSC
    return exact if abs(rate - exact) < Fraction(1, 200) else rate


def read_limit(text: str) -> float | None:
    """Seconds, or off."""
    if text == "off":
        return None
    try:
        seconds: float = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is neither a number of seconds nor off") from error
    if not 0 <= seconds < math.inf:
        raise argparse.ArgumentTypeError("a limit is 0 or more seconds")
    return seconds


def parse_report_path(text: str) -> Path:
    """A .json file, or - for standard output. Any other name is most likely a film whose place came one too early."""
    if text != "-" and Path(text).suffix.lower() != ".json":
        raise argparse.ArgumentTypeError(f"{text!r} does not end in .json, so it is not written over")
    return Path(text)


def parse_spans(text: str) -> tuple[Span, ...]:
    """0:1.5,28: where a missing start is the beginning and a missing end is the end of the file."""
    spans: list[Span] = []
    for part in text.split(","):
        start, colon, end = part.strip().partition(":")
        try:
            span: Span = Span(float(start or 0), float(end or math.inf))
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"{part!r} is not a stretch such as 0:1.5") from error
        if not colon or span.end <= span.start:
            raise argparse.ArgumentTypeError(f"{part!r} is not a stretch such as 0:1.5")
        spans.append(span)
    return tuple(spans)


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="media-check",
        description="Decode finished video or audio files and check them. Damage, cut-off files and long black, still or silent "
        "stretches are always looked for; the rest only when you say what it should be.",
        epilog="Exit code 0 means every file passed, 1 that a file has a problem, 2 that a file could not be measured.",
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    facts: argparse._ArgumentGroup = parser.add_argument_group("what the file should be")
    facts.add_argument("--size", type=parse_size, metavar="WxH", help="picture size as shown")
    facts.add_argument("--fps", type=parse_rate, metavar="RATE", help="60, 59.94 or 60000/1001; the pace must be even too")
    facts.add_argument("--frames", type=int, metavar="N", help="number of frames that decode")
    facts.add_argument("--duration", type=float, metavar="SECONDS")
    facts.add_argument("--tolerance", type=float, default=0.05, metavar="SECONDS", help="for --duration (default 0.05)")
    facts.add_argument("--video-codec", metavar="NAME", help="h264, hevc, prores, vp9 and so on")
    facts.add_argument("--pix-fmt", metavar="NAME", help="yuv420p and so on")
    facts.add_argument("--color", metavar="NAME", help="all three color tags, such as bt709")
    facts.add_argument("--audio", choices=["any", "required", "none"], default="any")
    facts.add_argument("--audio-codec", metavar="NAME")
    facts.add_argument("--sample-rate", type=int, metavar="HZ")
    facts.add_argument("--channels", type=int, metavar="N")
    facts.add_argument("--faststart", action="store_true", help="the index of an MP4 or MOV must be at the front")
    facts.add_argument("--loudness", type=float, metavar="LUFS")
    facts.add_argument("--loudness-tolerance", type=float, default=1.0, metavar="LU", help="(default 1)")
    facts.add_argument("--true-peak", type=float, metavar="DBTP", help="the highest true peak allowed")
    limits: argparse._ArgumentGroup = parser.add_argument_group("limits, in seconds or off")
    limits.add_argument("--max-black", type=read_limit, default=0.5, metavar="SECONDS", help="(default 0.5)")
    limits.add_argument("--max-still", type=read_limit, default=5.0, metavar="SECONDS", help="(default 5)")
    limits.add_argument("--max-silence", type=read_limit, default=5.0, metavar="SECONDS", help="(default 5)")
    limits.add_argument(
        "--max-end-gap", type=read_limit, default=0.1, metavar="SECONDS", help="between the ends of picture and sound (default 0.1)"
    )
    limits.add_argument("--allow-black", type=parse_spans, default=(), metavar="A:B,..", help="where black is meant")
    limits.add_argument("--allow-still", type=parse_spans, default=(), metavar="A:B,..", help="where a still picture is meant")
    limits.add_argument("--allow-silence", type=parse_spans, default=(), metavar="A:B,..", help="where silence is meant")
    limits.add_argument("--silence-db", type=float, default=SILENCE_DB, metavar="DB", help="silence is below this (default -50)")
    parser.add_argument("--timeout", type=float, metavar="SECONDS", help="give up on a file after this long")
    parser.add_argument(
        "--json", type=parse_report_path, metavar="PATH", help="write all facts and measurements to this .json file; - is standard output"
    )
    return parser


def _expected(arguments: Arguments) -> Expected:
    return Expected(
        size=arguments.size,
        frame_rate=arguments.fps,
        frames=arguments.frames,
        duration_seconds=arguments.duration,
        duration_tolerance_seconds=arguments.tolerance,
        video_codec=arguments.video_codec,
        pixel_format=arguments.pix_fmt,
        color=arguments.color,
        audio=arguments.audio,
        audio_codec=arguments.audio_codec,
        sample_rate=arguments.sample_rate,
        channels=arguments.channels,
        faststart=arguments.faststart,
        loudness_lufs=arguments.loudness,
        loudness_tolerance_lu=arguments.loudness_tolerance,
        most_true_peak_dbtp=arguments.true_peak,
        most_black_seconds=arguments.max_black,
        most_still_seconds=arguments.max_still,
        most_silence_seconds=arguments.max_silence,
        most_end_gap_seconds=arguments.max_end_gap,
        allow_black=arguments.allow_black,
        allow_still=arguments.allow_still,
        allow_silence=arguments.allow_silence,
    )


def summary(report: Report) -> str:
    """One line of facts."""
    media: Media = report.media
    parts: list[str] = []
    if media.video is not None:
        rate: str = f"{float(media.video.frame_rate):.5g} fps" if media.video.frame_rate is not None else "no frame rate"
        parts.append(f"{media.video.codec} {media.video.width}x{media.video.height} {rate} {media.video.pixel_format}")
    if media.audio is not None:
        parts.append(f"{media.audio.codec} {media.audio.sample_rate} Hz {media.audio.channels} ch")
    if not isinstance(report.measurement, Damaged):
        if report.measurement.picture is not None:
            parts.append(f"{report.measurement.picture.frames} frames, {report.measurement.picture.end_seconds:.2f} s")
        elif report.measurement.sound is not None:
            parts.append(f"{report.measurement.sound.end_seconds:.2f} s")
        if report.measurement.sound is not None:
            loudness: float = report.measurement.sound.loudness.integrated
            peak: float = report.measurement.sound.loudness.true_peak
            parts.append("silent" if loudness == -math.inf else f"{loudness:.1f} LUFS, {peak:.1f} dBTP")
    return "; ".join(parts)


def plain(value: object) -> object:
    """A value that JSON can hold: paths and rates as text, and null for the -inf of silence."""
    if isinstance(value, Span):
        return {"start": plain(value.start), "end": plain(value.end)}
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (Path, Fraction)):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _show(report: Report, out: Literal["stdout", "stderr"]) -> None:
    lines: list[str] = [f"{report.media.path}: {summary(report)}"]
    lines += [f"  problem  {problem.check}: {problem.message}" for problem in report.problems]
    lines += [f"  warning  {warning}" for warning in report.warnings]
    lines.append(f"  {'passed' if report.passed else 'FAILED'}")
    print("\n".join(lines), file=sys.stdout if out == "stdout" else sys.stderr)


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    parser: argparse.ArgumentParser = _parser()
    arguments: Arguments = parser.parse_args(argv, namespace=Arguments())
    if arguments.max_silence is not None and arguments.max_silence < SHORTEST_SILENCE_SECONDS:
        parser.error(f"--max-silence is at least {SHORTEST_SILENCE_SECONDS:g}, the shortest silence that is measured")
    show_any_name()
    is_json_on_stdout: bool = arguments.json is not None and str(arguments.json) == "-"
    expected: Expected = _expected(arguments)
    records: list[object] = []
    code: int = 0
    for file in arguments.files:
        try:
            report: Report = check(file, expected, silence_db=arguments.silence_db, timeout_seconds=arguments.timeout)
        except MediaError as error:
            print(f"{file}: not measured: {error}", file=sys.stderr)
            records.append({"passed": False, "media": {"path": str(file)}, "not_measured": str(error)})
            code = 2
            continue
        records.append(plain({"passed": report.passed, **asdict(report)}))
        _show(report, "stderr" if is_json_on_stdout else "stdout")
        if not report.passed:
            code = max(code, 1)
    if arguments.json is not None:
        text: str = json.dumps(records, indent=2, allow_nan=False)
        if is_json_on_stdout:
            print(text)
        else:
            try:
                arguments.json.write_text(text + "\n", encoding="utf-8")
            except OSError as error:
                print(f"{arguments.json}: not written: {error}", file=sys.stderr)
                return 2
    return code
