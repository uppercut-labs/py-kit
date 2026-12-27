"""The voice-bed-mix command."""

from __future__ import annotations

import argparse
import io
import math
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from uppercut_ffmpeg_loudness import Measure

from .mix import Mix, Mixed, MixError, put_in_video, refuse_to_overwrite, render
from .plan import PlanError, read_plan


class Arguments(argparse.Namespace):
    """The command line, parsed."""

    plan: Path
    out: Path
    into: Path | None
    stems: Path | None
    loudness: float
    true_peak: float


def _level(text: str) -> float:
    try:
        level: float = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a level such as -14") from error
    if not math.isfinite(level):
        raise argparse.ArgumentTypeError(f"{text!r} is not a level such as -14")
    return level


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="voice-bed-mix",
        description="Mix music and effects under a voice from a JSON plan, to a set loudness.",
        epilog="Exit code 0 means the file was written and measured, 1 that it could not be made as asked, 2 a wrong command.",
    )
    parser.add_argument("plan", type=Path, metavar="PLAN.json")
    parser.add_argument("--out", required=True, type=Path, metavar="FILE", help="the mix, or the video when --into is given")
    parser.add_argument("--into", type=Path, metavar="VIDEO", help="write a copy of this video with the mix as its sound")
    parser.add_argument("--stems", type=Path, metavar="FOLDER", help="also write voice.wav, bed.wav and effects.wav")
    parser.add_argument("--loudness", type=_level, default=-14.0, metavar="LUFS", help="(default -14)")
    parser.add_argument("--true-peak", type=_level, default=-1.0, metavar="DBTP", help="(default -1)")
    return parser


def _run(mix: Mix, arguments: Arguments) -> tuple[Mixed, Measure]:
    if arguments.into is None:
        mixed: Mixed = _render(mix, arguments, arguments.out)
        return mixed, mixed.loudness
    refuse_to_overwrite([arguments.out], [arguments.into, *mix.files])
    with tempfile.TemporaryDirectory(prefix="voice-bed-mix-") as folder:
        sound: Path = Path(folder, "mix.wav")
        mixed = _render(mix, arguments, sound)
        return mixed, put_in_video(arguments.into, sound, arguments.out, true_peak=arguments.true_peak)


def _render(mix: Mix, arguments: Arguments, out: Path) -> Mixed:
    return render(mix, out, target_lufs=arguments.loudness, true_peak=arguments.true_peak, stems=arguments.stems)


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    arguments: Arguments = _parser().parse_args(argv, namespace=Arguments())
    show_any_name()
    try:
        mix: Mix = read_plan(arguments.plan)
        mixed, loudness = _run(mix, arguments)
    except (MixError, PlanError) as error:
        print(f"voice-bed-mix: {error}", file=sys.stderr)
        return 1
    print(f"{arguments.out}: {loudness.integrated:.1f} LUFS, {loudness.true_peak:.1f} dBTP")
    if mix.beds:
        print(f"  the bed is down for {', '.join(f'{span.start:.2f}-{span.end:.2f}' for span in mixed.speech)} s")
    if mixed.limited_db:
        print(f"  the loudest peak was limited by {mixed.limited_db:.1f} dB")
    return 0
