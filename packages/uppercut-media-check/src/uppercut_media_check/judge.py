"""What a file should be, and the ways in which a measured file is not that."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal, TypeAlias

from .facts import Audio, Media, Video, probe
from .measure import SILENCE_DB, Damaged, Measured, Measurement, Picture, Sound, Span, measure

RATE_TOLERANCE: Final[float] = 0.01
ALLOWED_SLACK_SECONDS: Final[float] = 0.05
LENGTH_SLACK_SECONDS: Final[float] = 0.25

CheckName: TypeAlias = Literal[
    "decode", "length", "picture", "size", "frame-rate", "frames", "duration", "video-codec", "audio-codec", "pixel-format", "color",
    "audio", "sample-rate", "channels", "faststart", "black", "still", "silence", "ends", "loudness", "true-peak",
]  # fmt: skip


@dataclass(frozen=True)
class Expected:
    """What the file should be. Facts left at None are not checked. A limit of None turns that check off."""

    size: tuple[int, int] | None = None
    frame_rate: Fraction | None = None
    frames: int | None = None
    duration_seconds: float | None = None
    duration_tolerance_seconds: float = 0.05
    video_codec: str | None = None
    pixel_format: str | None = None
    color: str | None = None
    audio: Literal["any", "required", "none"] = "any"
    audio_codec: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    faststart: bool = False
    loudness_lufs: float | None = None
    loudness_tolerance_lu: float = 1.0
    most_true_peak_dbtp: float | None = None
    most_black_seconds: float | None = 0.5
    most_still_seconds: float | None = 5.0
    most_silence_seconds: float | None = 5.0
    most_end_gap_seconds: float | None = 0.1
    allow_black: tuple[Span, ...] = ()
    allow_still: tuple[Span, ...] = ()
    allow_silence: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Problem:
    """One way in which the file is not what was expected."""

    check: CheckName
    message: str


@dataclass(frozen=True)
class Report:
    """The facts, the measurements and the verdict. Warnings are things that trip up an edit; they never fail a file."""

    media: Media
    measurement: Measurement
    problems: tuple[Problem, ...]
    warnings: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.problems


def check(
    path: str | Path,
    expected: Expected = Expected(),
    *,
    silence_db: float = SILENCE_DB,
    timeout_seconds: float | None = None,
) -> Report:
    """Read, decode and judge one file. Raises MediaError when it could not be measured, which is never a pass."""
    media: Media = probe(path)
    measurement: Measurement = measure(media, silence_db=silence_db, timeout_seconds=timeout_seconds)
    return Report(
        media=media,
        measurement=measurement,
        problems=judge(media, measurement, expected),
        warnings=warnings_for(media, measurement),
    )


def _is_near(actual: float, wanted: float, tolerance: float) -> bool:
    """False as well when one of them is not a number, so that a sum gone wrong cannot pass a file."""
    return abs(actual - wanted) <= tolerance


def judge(media: Media, measurement: Measurement, expected: Expected) -> tuple[Problem, ...]:
    """Every problem of a measured file. A damaged file is judged on its facts and the damage only."""
    problems: list[Problem] = [*_video_facts(media.video, expected), *_audio_facts(media.audio, expected)]
    if expected.faststart and media.is_faststart is None:
        problems.append(Problem("faststart", f"only an MP4 or MOV can be faststart, and this is {media.container}"))
    elif expected.faststart and not media.is_faststart:
        problems.append(Problem("faststart", "the index is not at the front of the file, so it cannot play while it loads"))
    if isinstance(measurement, Damaged):
        where: str = f"it is damaged or cut off after {measurement.seconds_before:.2f} s"
        return (Problem("decode", f"{where}: ffmpeg says {'; '.join(measurement.errors)}"), *problems)
    problems += _length(media, measurement, expected)
    if measurement.picture is not None:
        problems += _picture(measurement.picture, expected)
    elif expected.frames is not None:
        problems.append(Problem("picture", "there is no picture to count frames of"))
    if measurement.sound is not None:
        problems += _silence(measurement.sound, expected)
    problems += _loudness(measurement.sound, expected)
    return tuple(problems)


def warnings_for(media: Media, measurement: Measurement) -> tuple[str, ...]:
    """Things that are allowed but that quietly go wrong when the file is edited or converted."""
    found: list[str] = []
    video: Video | None = media.video
    if video is not None:
        if isinstance(measurement, Measured) and measurement.picture is not None and not measurement.picture.is_steady:
            found.append("the frame rate varies: make it constant before cutting by frame number")
        if None in (video.color.primaries, video.color.transfer, video.color.matrix):
            found.append("color tags are missing: players have to guess, and an HD picture can shift in color")
        if video.rotation:
            found.append(f"the picture is stored turned by {video.rotation} degrees: tools that ignore the tag show it sideways")
        if video.width % 2 or video.height % 2:
            found.append("the width or height is odd: H.264 with 4:2:0 color needs even ones")
    if media.audio_streams > 1:
        found.append(f"there are {media.audio_streams} sound streams: only the first was measured")
    return tuple(found)


def _differs(check_name: CheckName, what: str, actual: object, wanted: object) -> list[Problem]:
    return [] if actual == wanted else [Problem(check_name, f"the {what} is {actual or 'not given'}, not {wanted}")]


def _video_facts(video: Video | None, expected: Expected) -> list[Problem]:
    problems: list[Problem] = []
    if video is None:
        wanted: tuple[object, ...] = (
            expected.size, expected.frame_rate, expected.video_codec, expected.pixel_format, expected.color,
        )  # fmt: skip
        return [Problem("picture", "there is no picture")] if any(item is not None for item in wanted) else []
    if expected.size is not None:
        problems += _differs("size", "size", f"{video.width}x{video.height}", "{}x{}".format(*expected.size))
    if expected.frame_rate is not None:
        rate: float = float(video.frame_rate or 0)
        if abs(rate - float(expected.frame_rate)) > RATE_TOLERANCE:
            problems.append(Problem("frame-rate", f"the frame rate is {rate:.3f}, not {float(expected.frame_rate):.3f}"))
    if expected.video_codec is not None:
        problems += _differs("video-codec", "video codec", video.codec, expected.video_codec)
    if expected.pixel_format is not None:
        problems += _differs("pixel-format", "pixel format", video.pixel_format, expected.pixel_format)
    if expected.color is not None:
        problems += _differs("color", "color primaries tag", video.color.primaries, expected.color)
        problems += _differs("color", "color transfer tag", video.color.transfer, expected.color)
        problems += _differs("color", "color matrix tag", video.color.matrix, expected.color)
    return problems


def _audio_facts(audio: Audio | None, expected: Expected) -> list[Problem]:
    if audio is None:
        wanted: tuple[object, ...] = (expected.audio_codec, expected.sample_rate, expected.channels)
        is_missing: bool = expected.audio == "required" or any(item is not None for item in wanted)
        return [Problem("audio", "there is no sound stream")] if is_missing else []
    problems: list[Problem] = []
    if expected.audio == "none":
        problems.append(Problem("audio", "there is a sound stream, and there should be none"))
    if expected.audio_codec is not None:
        problems += _differs("audio-codec", "audio codec", audio.codec, expected.audio_codec)
    if expected.sample_rate is not None:
        problems += _differs("sample-rate", "sample rate", audio.sample_rate, expected.sample_rate)
    if expected.channels is not None:
        problems += _differs("channels", "number of channels", audio.channels, expected.channels)
    return problems


def _length(media: Media, measured: Measured, expected: Expected) -> list[Problem]:
    problems: list[Problem] = []
    ends: list[float] = [track.end_seconds for track in (measured.picture, measured.sound) if track is not None]
    actual: float = max(ends)
    stated: float | None = media.duration_seconds
    if stated is not None and not measured.has_estimated_duration and stated - actual > LENGTH_SLACK_SECONDS:
        problems.append(Problem("length", f"the file says it lasts {stated:.2f} s, but only {actual:.2f} s came out: it is cut off"))
    if expected.duration_seconds is not None:
        length: float = measured.picture.end_seconds if measured.picture is not None else actual
        if not _is_near(length, expected.duration_seconds, expected.duration_tolerance_seconds):
            problems.append(Problem("duration", f"it lasts {length:.3f} s, not {expected.duration_seconds:.3f} s"))
    if expected.most_end_gap_seconds is not None and measured.picture is not None and measured.sound is not None:
        gap: float = measured.sound.end_seconds - measured.picture.end_seconds
        if abs(gap) > expected.most_end_gap_seconds:
            when: str = "after" if gap > 0 else "before"
            problems.append(Problem("ends", f"the sound ends {abs(gap):.2f} s {when} the picture"))
    return problems


def _picture(picture: Picture, expected: Expected) -> list[Problem]:
    problems: list[Problem] = []
    if expected.frames is not None and picture.frames != expected.frames:
        problems.append(Problem("frames", f"it has {picture.frames} frames, not {expected.frames}"))
    if expected.frame_rate is not None and not picture.is_steady:
        problems.append(Problem("frame-rate", "the frames do not come at an even pace"))
    whole: Span = Span(picture.start_seconds, picture.end_seconds)
    black: list[Problem] = _too_long(
        "black", "the picture is black", picture.black, whole, expected.most_black_seconds, expected.allow_black
    )
    still: list[Problem] = _too_long(
        "still", "the picture stands still", picture.still, whole, expected.most_still_seconds, expected.allow_still
    )
    # Black does not move either. Saying so once is enough.
    is_all_black: bool = bool(black) and _covers(picture.black, whole)
    return problems + (black if is_all_black else black + still)


def _silence(sound: Sound, expected: Expected) -> list[Problem]:
    whole: Span = Span(sound.start_seconds, sound.end_seconds)
    return _too_long("silence", "it is silent", sound.silence, whole, expected.most_silence_seconds, expected.allow_silence)


def _covers(spans: Sequence[Span], whole: Span) -> bool:
    return any(span.start <= whole.start + ALLOWED_SLACK_SECONDS and span.end >= whole.end - ALLOWED_SLACK_SECONDS for span in spans)


def _too_long(
    name: Literal["black", "still", "silence"],
    what: str,
    spans: Sequence[Span],
    whole: Span,
    limit: float | None,
    allowed: Sequence[Span],
) -> list[Problem]:
    """The stretches over the limit, and one that fills the whole file however short that is."""
    if limit is None:
        return []
    problems: list[Problem] = []
    for span in spans:
        is_allowed: bool = any(
            span.start >= free.start - ALLOWED_SLACK_SECONDS and span.end <= free.end + ALLOWED_SLACK_SECONDS for free in allowed
        )
        if is_allowed:
            continue
        if _covers([span], whole):
            problems.append(Problem(name, f"{what} from start to end"))
        elif span.seconds > limit:
            problems.append(Problem(name, f"{what} from {span.start:.2f} to {span.end:.2f} s; the limit is {limit:g} s"))
    return problems


def _loudness(sound: Sound | None, expected: Expected) -> list[Problem]:
    wanted: float | None = expected.loudness_lufs
    peak: float | None = expected.most_true_peak_dbtp
    if wanted is None and peak is None:
        return []
    if sound is None:
        return [Problem("loudness", "there is no sound to measure")]
    if sound.loudness.integrated == -math.inf:
        return [Problem("loudness", "the sound is silent")]
    problems: list[Problem] = []
    if wanted is not None and not _is_near(sound.loudness.integrated, wanted, expected.loudness_tolerance_lu):
        problems.append(Problem("loudness", f"the loudness is {sound.loudness.integrated:.1f} LUFS, not {wanted:g}"))
    if peak is not None and not sound.loudness.true_peak <= peak:
        problems.append(Problem("true-peak", f"the true peak is {sound.loudness.true_peak:.1f} dBTP, over {peak:g}"))
    return problems
