"""The speech-cut command."""

from __future__ import annotations

import argparse
import io
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal

from uppercut_speech_check import SpeechCheckError, read_levels
from uppercut_transcript import TranscriptError, Word, group_words, read_transcript, write_captions, write_words

from .cut import SOUND_FPS, Cut, Placed, SpeechCutError, at_times, in_a_row, refuse_to_overwrite
from .files import SavedCut, read_plan, write_plan
from .plan import DEFAULT_RULES, CutRules, Plan, Removal, Span, plan_cut
from .render import DEFAULT_OPTIONS, PICTURE_ENDINGS, Media, Rendered, RenderOptions, lay_over, read_media, render_cut

EPILOG: Final[str] = (
    "Exit code 0 is done, 1 means the file was made but a join has sound on it, 2 that nothing was made. "
    "Times are seconds or minutes:seconds."
)

CAPTION_KINDS: Final[tuple[str, ...]] = (".srt", ".vtt", ".json")


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    command: str = ""
    recording: Path = Path()
    plan: Path = Path()
    out: Path = Path()
    words: Path | None = None
    captions: list[Path] = field(default_factory=list)
    fps: Fraction | None = None
    max_pause: float = (DEFAULT_RULES.max_pause_ms or 0) / 1000
    keep_pause: float = DEFAULT_RULES.keep_pause_ms / 1000
    lead: float = (DEFAULT_RULES.lead_ms or 0) / 1000
    tail: float = (DEFAULT_RULES.tail_ms or 0) / 1000
    silence_db: float = DEFAULT_RULES.silence_db
    restarts: Literal["cut", "suggest", "ignore"] = DEFAULT_RULES.restarts
    remove: list[Span] = field(default_factory=list)
    protect: list[Span] = field(default_factory=list)
    select: list[Span] | None = None
    encoder: str | None = None
    filter: str | None = None
    takes: list[Path] = field(default_factory=list)
    at: list[int] | None = None
    gap: float = 0.4
    over: Path | None = None
    keep_sound: float | None = None


def show_any_text() -> None:
    """A word that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs the command and returns its exit code."""
    options: Options = _parser().parse_args(arguments, namespace=Options())
    show_any_text()
    try:
        if options.command == "plan":
            return _plan(options)
        return _render(options) if options.command == "render" else _lay(options)
    except (SpeechCutError, SpeechCheckError, TranscriptError, OSError) as error:
        print(f"speech-cut: {error}", file=sys.stderr)
        return 2


def _plan(options: Options) -> int:
    refuse_to_overwrite(options.out, [options.recording, *([] if options.words is None else [options.words])])
    media: Media = read_media(options.recording)
    words: tuple[Word, ...] = ()
    if options.words is not None:
        words = read_transcript(options.words).words
        if not words:
            raise SpeechCutError(f"{options.words} has no word times")
    rules: CutRules = CutRules(
        max_pause_ms=_ms(options.max_pause),
        keep_pause_ms=_ms(options.keep_pause),
        lead_ms=_ms(options.lead),
        tail_ms=_ms(options.tail),
        restarts=options.restarts,
        silence_db=options.silence_db,
    )
    plan: Plan = plan_cut(
        words,
        read_levels(options.recording),
        options.fps or media.fps or SOUND_FPS,
        rules,
        remove=options.remove,
        protect=options.protect,
        select=options.select,
    )
    write_plan(options.out, plan, {"talk": options.recording})
    for removal in plan.removed:
        print(f"cut     {_say(removal)}")
    for removal in plan.suggested:
        print(f"look at {_say(removal)}")
    for ms in plan.hard_cuts_ms:
        print(f"warning {_clock(ms)} is a cut through sound: there is no silence between the words")
    print(f"{_clock(media.duration_ms)} becomes {_clock(plan.cut.duration_ms)} in {_count(len(plan.cut.parts))}")
    return 0


def _render(options: Options) -> int:
    saved: SavedCut = read_plan(options.plan)
    if options.captions and not saved.words:
        raise SpeechCutError(f"{options.plan} has no words, so there is nothing to write captions from")
    for target in options.captions:
        if target.suffix.lower() not in CAPTION_KINDS:
            raise SpeechCutError(f"{target}: captions are written as {', '.join(CAPTION_KINDS)}")
        refuse_to_overwrite(target, [options.plan, options.out, *saved.sources.values()])
    render_options: RenderOptions = RenderOptions(
        encoder=DEFAULT_OPTIONS.encoder if options.encoder is None else tuple(options.encoder.split()),
        picture_filter=options.filter,
    )
    return _finish(render_cut(saved.cut, saved.sources, options.out, render_options), saved.words, options)


def _lay(options: Options) -> int:
    refuse_to_overwrite(options.out, options.takes)
    names: dict[str, Path] = {f"take {number}": path for number, path in enumerate(options.takes, 1)}
    lengths: dict[str, int] = {name: read_media(path).duration_ms for name, path in names.items()}
    cut: Cut
    if options.at is None:
        cut = in_a_row(lengths, lead_ms=_ms(options.lead), gap_ms=_ms(options.gap), tail_ms=_ms(options.tail))
    elif len(options.at) != len(names):
        raise SpeechCutError(f"--at has {len(options.at)} times for {len(names)} takes")
    else:
        cut = at_times(
            [Placed(name, length, start) for (name, length), start in zip(lengths.items(), options.at, strict=True)]
        )
    if options.over is None:
        return _finish(render_cut(cut, names, options.out), (), options)
    voice: Path = options.out.with_name(f".{options.out.stem}.voice.wav")
    try:
        render_cut(cut, names, voice)
        media: Media = lay_over(voice, options.over, options.out, picture_sound_db=options.keep_sound)
    finally:
        voice.unlink(missing_ok=True)
    print(f"{options.out}: {_clock(media.duration_ms)}")
    return 0


def _finish(rendered: Rendered, words: Sequence[Word], options: Options) -> int:
    pictures: str = f", {rendered.frames} frames" if rendered.path.suffix.lower() in PICTURE_ENDINGS else ""
    print(f"{rendered.path}: {_clock(rendered.duration_ms)}{pictures}")
    for target in options.captions:
        if target.suffix.lower() == ".json":
            write_words(target, words)
        else:
            write_captions(target, group_words(words, until_ms=rendered.duration_ms))
        print(target)
    for ms in rendered.loud_joins_ms:
        print(f"listen to the join at {_clock(ms)}: there is sound on it")
    return 1 if rendered.loud_joins_ms else 0


def _say(removal: Removal) -> str:
    length: float = (removal.end_ms - removal.start_ms) / 1000
    said: str = f": {removal.text}" if removal.text else ""
    return f"{_clock(removal.start_ms)} to {_clock(removal.end_ms)}, {length:.1f} s, {removal.reason}{said}"


def _count(pieces: int) -> str:
    return "1 piece" if pieces == 1 else f"{pieces} pieces"


def _clock(ms: int) -> str:
    return f"{ms // 60_000}:{ms % 60_000 / 1000:05.2f}"


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def _seconds(text: str) -> float:
    try:
        seconds: float = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from error
    if not 0 <= seconds < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds")
    return seconds


def _time(text: str) -> int:
    minutes, colon, seconds = text.rpartition(":")
    if colon and not minutes.isdecimal():
        raise argparse.ArgumentTypeError(f"{text!r} is not a time")
    return _ms(_seconds(seconds) + (60 * int(minutes) if colon else 0))


def _times(text: str) -> list[int]:
    return [_time(part) for part in text.split(",")]


def _span(text: str) -> Span:
    start, dash, end = text.partition("-")
    if not dash:
        raise argparse.ArgumentTypeError(f"{text!r} must look like 12.5-15 or 1:02-1:10")
    return _time(start), _time(end)


def _rate(text: str) -> Fraction:
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise argparse.ArgumentTypeError(f"{text!r} must look like 30 or 30000/1001") from error


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="speech-cut", description="Cuts pauses, mistakes and marked parts out of a talk.", epilog=EPILOG
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)

    plan: argparse.ArgumentParser = commands.add_parser(
        "plan", help="decide what goes, and write it down", argument_default=argparse.SUPPRESS
    )
    plan.add_argument("recording", type=Path)
    plan.add_argument("out", type=Path, help="the plan to write (.json)")
    plan.add_argument(
        "--words", type=Path, help="word times of the recording: needed for fillers, retakes and captions"
    )
    plan.add_argument("--max-pause", type=_seconds, metavar="SECONDS", help="a longer pause is shortened (0.7)")
    plan.add_argument("--keep-pause", type=_seconds, metavar="SECONDS", help="what stays of it (0.3)")
    plan.add_argument("--lead", type=_seconds, metavar="SECONDS", help="silence kept before the first word (0.2)")
    plan.add_argument("--tail", type=_seconds, metavar="SECONDS", help="silence kept after the last word (0.5)")
    plan.add_argument("--silence-db", type=float, metavar="DB", help="quieter than this is silence (-45)")
    plan.add_argument("--restarts", choices=["cut", "suggest", "ignore"], help="sentences that start again (suggest)")
    plan.add_argument("--remove", type=_span, action="append", metavar="FROM-TO", help="a part that goes")
    plan.add_argument("--protect", type=_span, action="append", metavar="FROM-TO", help="a part nothing touches")
    plan.add_argument("--select", type=_span, action="append", metavar="FROM-TO", help="keep only these, in this order")
    plan.add_argument("--fps", type=_rate, help="frame rate of the result (the recording's)")

    render: argparse.ArgumentParser = commands.add_parser(
        "render", help="make the video or the sound of a plan", argument_default=argparse.SUPPRESS
    )
    render.add_argument("plan", type=Path)
    render.add_argument("out", type=Path, help="a video (.mp4, .mov, .mkv) or sound (.wav, .m4a, .mp3, .flac)")
    render.add_argument(
        "--captions", type=Path, action="append", metavar="FILE", help="also write .srt, .vtt or word .json"
    )
    render.add_argument("--encoder", metavar="ARGUMENTS", help="ffmpeg's arguments for the picture")
    render.add_argument("--filter", metavar="FILTER", help="an ffmpeg filter for the picture, such as a crop")

    lay: argparse.ArgumentParser = commands.add_parser(
        "lay", help="lay narration takes on one track", argument_default=argparse.SUPPRESS
    )
    lay.add_argument("out", type=Path, help="the voice track, or the video with --over")
    lay.add_argument("takes", type=Path, nargs="+")
    lay.add_argument("--at", type=_times, metavar="TIMES", help="when each take starts, such as 0.5,12,1:04.2")
    lay.add_argument("--lead", type=_seconds, metavar="SECONDS", help="without --at: silence before the first take (0.2)")
    lay.add_argument("--gap", type=_seconds, metavar="SECONDS", help="without --at: silence between takes (0.4)")
    lay.add_argument("--tail", type=_seconds, metavar="SECONDS", help="without --at: silence after the last take (0.5)")
    lay.add_argument("--over", type=Path, metavar="VIDEO", help="put the voice over this video")
    lay.add_argument("--keep-sound", type=float, metavar="DB", help="keep the video's own sound at this gain")
    return parser
