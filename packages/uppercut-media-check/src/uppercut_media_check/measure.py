"""Decode a file once and measure it: every frame time, black and still picture, silence and loudness.

ffmpeg's exit code is not enough to say that a file is whole. Without -xerror it is 0 for an MP4 that ends half way,
and even with it, it is 0 for a WebM that ends half way or an MP4 with damaged data in the middle. So any line that
ffmpeg logs as an error counts, and so does a file that says it is longer than what came out.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal, NamedTuple, TypeAlias

from uppercut_ffmpeg_loudness import LoudnessError, Measure, parse_ebur128_summary

from .facts import ERROR_TAIL_CHARACTERS, Audio, Media, MediaError, Video, find_tool

BLACK_PIXEL: Final[float] = 0.04
"""How bright a black pixel may be: luma 24 of 255 in a normal video, where true black is 16."""
BLACK_SHARE: Final[float] = 0.998
"""How much of a frame must be black. Lower values call a dark page with little on it black."""
SILENCE_DB: Final[float] = -50.0
SHORTEST_SILENCE_SECONDS: Final[float] = 0.1
SILENCE_PROOF_SECONDS: Final[float] = 0.2
STEADY_SLACK_SECONDS: Final[float] = 0.002
MOST_ERRORS_KEPT: Final[int] = 5

LOG_LINE: Final[re.Pattern[str]] = re.compile(r"^(?:\[([^\]@]+) @ [^\]]+\] )?\[(error|fatal|panic)\] (.*)$")
SILENCE_EDGE: Final[re.Pattern[str]] = re.compile(r"\bsilence_(start|end): (-?[0-9.]+(?:e[-+]?\d+)?)")
Listing: TypeAlias = Literal["all", "dark", "light", "changed", "sound"]
LISTINGS: Final[tuple[Listing, ...]] = ("all", "dark", "light", "changed", "sound")
OUTPUT_CONTEXTS: Final[frozenset[str]] = frozenset({"framecrc", "null"})
OPUS_END: Final[str] = "Error parsing Opus packet header."
"""ffmpeg 8.0 logs this once at the end of every whole file with Opus sound. A damaged packet adds another one."""

# The picture goes four ways. "all" lists every frame. "changed" lists the frames that differ from the one listed
# before: mpdecimate compares blocks of 8x8 pixels, so a small moving thing counts and the noise of an encoder does not.
# "dark" and "light" list the frames where black starts and ends. Three frames are added after the last one. The first,
# magenta, closes a black end. The black one and the magenta one after it are a start and an end that must always be
# there, which proves that the filter ran.
PICTURE_GRAPH: Final[str] = (
    "[0:{index}]split=3[all][b][c];"
    "[b]scale=out_range=tv,format=yuv420p,"
    "tpad=stop=1:stop_mode=add:color=magenta,tpad=stop=1:stop_mode=add:color=black,"
    "tpad=stop=1:stop_mode=add:color=magenta,"
    "blackdetect=d=0:pic_th={share}:pix_th={pixel},split[b1][b2];"
    "[b1]metadata=mode=select:key=lavfi.black_start[dark];"
    "[b2]metadata=mode=select:key=lavfi.black_end[light];"
    "[c]scale=out_range=tv,format=yuv420p,mpdecimate=hi=1024:lo=448:frac=0.5[changed]"
)
# The added silence is the same kind of proof for silencedetect.
SOUND_GRAPH: Final[str] = (
    "[0:{index}]asplit=3[sound][s][l];"
    "[s]apad=pad_dur={proof},silencedetect=n={floor}dB:d={shortest}[silence];"
    "[l]ebur128=peak=true:framelog=verbose[level]"
)


class Span(NamedTuple):
    """A stretch of time, in seconds from the start of the file."""

    start: float
    end: float

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Picture:
    """The decoded picture. `is_steady` says whether every frame came at an even pace."""

    frames: int
    start_seconds: float
    end_seconds: float
    is_steady: bool
    black: tuple[Span, ...]
    still: tuple[Span, ...]


@dataclass(frozen=True)
class Sound:
    """The first decoded sound stream. Silence reads as -inf in `loudness`."""

    start_seconds: float
    end_seconds: float
    silence: tuple[Span, ...]
    loudness: Measure


@dataclass(frozen=True)
class Measured:
    """The whole file was decoded without an error."""

    picture: Picture | None
    sound: Sound | None
    has_estimated_duration: bool


@dataclass(frozen=True)
class Damaged:
    """ffmpeg reported errors. Nothing after the first one is known, so nothing else is measured."""

    errors: tuple[str, ...]
    frames_before: int
    seconds_before: float


Measurement: TypeAlias = Measured | Damaged


class _Entry(NamedTuple):
    """One decoded frame: when it starts and how long it lasts."""

    start: Fraction
    length: Fraction


class _Run(NamedTuple):
    """One run of ffmpeg over the file."""

    exit_code: int
    log: str
    listings: Mapping[Listing, list[_Entry]]


def measure(media: Media, *, silence_db: float = SILENCE_DB, timeout_seconds: float | None = None) -> Measurement:
    """Decode the picture and the first sound stream once. Raises MediaError when ffmpeg cannot measure the file."""
    run: _Run = _decode(media, silence_db, timeout_seconds, is_strict=True)
    errors: tuple[str, ...] = _errors(run.log)
    main: Listing = "all" if media.video is not None else "sound"
    if not run.listings[main]:
        # -xerror can stop ffmpeg before the first frame gets out. If frames come without it, the file is damaged;
        # if they don't, nothing was measured, and it may just as well be this ffmpeg that cannot do it.
        run = _decode(media, silence_db, timeout_seconds, is_strict=False)
        if not run.listings[main]:
            raise MediaError(f"nothing in {media.path} could be decoded: {'; '.join(errors) or run.log.strip()[-ERROR_TAIL_CHARACTERS:]}")
    if errors or run.exit_code != 0:
        return Damaged(
            errors=errors or (f"ffmpeg stopped with exit code {run.exit_code}",),
            frames_before=len(run.listings["all"]),
            seconds_before=float(_end(run.listings[main])),
        )
    return Measured(
        picture=_picture(run.listings) if media.video is not None else None,
        sound=_sound(run.listings["sound"], run.log) if media.audio is not None else None,
        has_estimated_duration="Estimating duration from bitrate" in run.log,
    )


def _decode(media: Media, silence_db: float, timeout_seconds: float | None, *, is_strict: bool) -> _Run:
    command: list[str] = [find_tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-loglevel", "repeat+level+info"]
    command += ["-xerror"] if is_strict else []
    with tempfile.TemporaryDirectory(prefix="media-check-") as folder:
        try:
            done: subprocess.CompletedProcess[str] = subprocess.run(
                [*command, "-i", f"file:{media.path}", *_outputs(media.video, media.audio, silence_db, Path(folder))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout_seconds,
                # Color codes, which another variable can force into the log, would hide the errors in it.
                env={**os.environ, "AV_LOG_FORCE_NOCOLOR": "1"},
            )
        except subprocess.TimeoutExpired as error:
            raise MediaError(f"measuring {media.path} took more than {timeout_seconds:g} s") from error
        return _Run(done.returncode, done.stderr, {name: _entries(Path(folder, name)) for name in LISTINGS})


def _outputs(video: Video | None, audio: Audio | None, silence_db: float, folder: Path) -> list[str]:
    graph: list[str] = []
    outputs: list[str] = []
    if video is not None:
        graph.append(PICTURE_GRAPH.format(index=video.index, share=BLACK_SHARE, pixel=BLACK_PIXEL))
        for name in ("all", "dark", "light", "changed"):
            outputs += _listed(name, folder)
    if audio is not None:
        graph.append(
            SOUND_GRAPH.format(
                index=audio.index,
                proof=SILENCE_PROOF_SECONDS,
                floor=silence_db,
                shortest=SHORTEST_SILENCE_SECONDS,
            )
        )
        outputs += [*_listed("sound", folder), "-map", "[silence]", "-map", "[level]", "-f", "null", "-"]
    return ["-filter_complex", ";".join(graph), *outputs]


def _listed(name: str, folder: Path) -> list[str]:
    # Each list is an output of its own. In one output, ffmpeg holds back every frame until each stream has had its
    # first, and "dark" may get none until the very end: the frames pile up until ffmpeg gives up.
    return ["-map", f"[{name}]", "-fps_mode", "passthrough", "-f", "framecrc", str(folder / name)]


def _entries(listing: Path) -> list[_Entry]:
    """The frames in one framecrc list: stream, dts, pts, duration, size, checksum, with the length of a tick on top."""
    entries: list[_Entry] = []
    if not listing.is_file():
        return entries
    tick: Fraction = Fraction(0)
    for line in listing.read_text(encoding="utf-8").splitlines():
        if line.startswith("#tb 0: "):
            tick = Fraction(line.removeprefix("#tb 0: "))
        elif line and not line.startswith("#"):
            fields: list[str] = line.split(",")
            entries.append(_Entry(int(fields[2]) * tick, int(fields[3]) * tick))
    return entries


def _errors(log: str) -> tuple[str, ...]:
    """What ffmpeg logged as an error, without repeats. Complaints of the two outputs that only count are left out."""
    found: Counter[str] = Counter()
    for line in log.splitlines():
        match: re.Match[str] | None = LOG_LINE.match(line)
        if match is not None and (match.group(1) or "") not in OUTPUT_CONTEXTS:
            found[match.group(3).strip()] += 1
    if found[OPUS_END] <= 1:
        del found[OPUS_END]
    return tuple(found)[:MOST_ERRORS_KEPT]


def _end(entries: Sequence[_Entry]) -> Fraction:
    return entries[-1].start + entries[-1].length


def _picture(listings: Mapping[Listing, list[_Entry]]) -> Picture:
    frames: list[_Entry] = listings["all"]
    dark: list[_Entry] = listings["dark"]
    light: list[_Entry] = listings["light"]
    changed: list[_Entry] = listings["changed"]
    end: Fraction = _end(frames)
    if not dark or len(dark) != len(light) or dark[-1].start < end or not changed:
        raise MediaError("ffmpeg did not report on black or still picture, so the picture was not measured")
    black: list[Span] = [Span(float(start.start), float(min(stop.start, end))) for start, stop in zip(dark[:-1], light[:-1])]
    shown: list[Fraction] = [frame.start for frame in changed]
    # Between two listed frames nothing changed. One frame shown for its normal time is not a still picture.
    still: list[Span] = [
        Span(float(start), float(stop)) for start, stop in zip(shown, [*shown[1:], end]) if stop - start > frames[0].length * 3 / 2
    ]
    return Picture(
        frames=len(frames),
        start_seconds=float(frames[0].start),
        end_seconds=float(end),
        is_steady=_is_steady([frame.start for frame in frames]),
        black=tuple(span for span in black if span.seconds > 0),
        still=tuple(still),
    )


def _is_steady(times: Sequence[Fraction]) -> bool:
    """Whether the frames sit on one even grid, give or take the rounding of a container that counts milliseconds."""
    if len(times) < 3:
        return True
    step: float = float(times[-1] - times[0]) / (len(times) - 1)
    first: float = float(times[0])
    return all(abs(float(time) - first - step * index) <= STEADY_SLACK_SECONDS for index, time in enumerate(times))


def _sound(blocks: list[_Entry], log: str) -> Sound:
    end: float = float(_end(blocks))
    silence: list[Span] = list(_silences(log))
    # The silence that was added after the end must have been found.
    if not silence or silence[-1].end < end + SHORTEST_SILENCE_SECONDS:
        raise MediaError("ffmpeg did not report on silence, so the sound was not measured")
    try:
        loudness: Measure = parse_ebur128_summary(log)
    except LoudnessError as error:
        raise MediaError(f"the loudness was not measured: {error}") from error
    if loudness.is_silent:
        loudness = Measure(integrated=-math.inf, true_peak=-math.inf, lra=None)
    within: list[Span] = [Span(max(0.0, span.start), min(span.end, end)) for span in silence]
    return Sound(
        start_seconds=float(blocks[0].start),
        end_seconds=end,
        silence=tuple(span for span in within if span.seconds >= SHORTEST_SILENCE_SECONDS),
        loudness=loudness,
    )


def _silences(log: str) -> Iterable[Span]:
    start: float | None = None
    for edge in SILENCE_EDGE.finditer(log):
        at: float = float(edge.group(2))
        if edge.group(1) == "start":
            start = at
        elif start is not None:
            yield Span(start, at)
            start = None
