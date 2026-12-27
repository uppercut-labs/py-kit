"""Voice, beds and effects to one sound track of a set loudness, through ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from array import array
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from uppercut_ffmpeg_loudness import LoudnessError, Measure, limiter_filter, volume_filter
from uppercut_ffmpeg_loudness import measure as measure_loudness
from uppercut_media_check import Damaged, Expected, Measurement, Media, MediaError, Report, Sound, Span, check, measure, probe

from .ducking import CURVE_RATE, Ducking, gain_curve, join_speech, speech_between

SAMPLE_RATE: Final[int] = 48_000
SPEECH_FLOOR_DB: Final[float] = 20.0
"""How far under the loudness of the voice a pause is."""
LOUDNESS_TOLERANCE_LU: Final[float] = 0.3
MOST_ATTEMPTS: Final[int] = 12
ERROR_TAIL_CHARACTERS: Final[int] = 800
CODECS: Final[Mapping[str, Sequence[str]]] = {
    ".wav": ("-c:a", "pcm_s24le"),
    ".flac": ("-c:a", "flac"),
    ".mp3": ("-c:a", "libmp3lame", "-b:a", "256k"),
    ".opus": ("-c:a", "libopus", "-b:a", "192k"),
}
STEMS: Final[tuple[str, ...]] = ("voice.wav", "bed.wav", "effects.wav")
# Both sides of a mono file get its full level. ffmpeg's own way to stereo makes it 3 dB quieter.
STEREO: Final[dict[int, str]] = {1: "pan=stereo|c0=c0|c1=c0"}


class MixError(RuntimeError):
    """The mix could not be made as asked; the message says why. No file was written."""


@dataclass(frozen=True)
class Bed:
    """Music from `start` to `end` in the mix, or to its end. A file that is shorter starts over.

    `under_voice_db` is how far its loudness is under that of the voice while nobody speaks. The ducking comes on top.
    """

    path: Path
    start: float = 0.0
    end: float | None = None
    under_voice_db: float = 10.0
    fade_in_seconds: float = 2.0
    fade_out_seconds: float = 3.0
    offset_seconds: float = 0.0


@dataclass(frozen=True)
class Effect:
    """A sound at one place. With `clears_bed` the music drops out just before it and comes back after it."""

    path: Path
    at: float
    gain_db: float = 0.0
    clears_bed: bool = False


@dataclass(frozen=True)
class Mix:
    """What to mix. `voice` may be a sound file or a video with sound.

    `speech` says when somebody speaks, for example from the timings of a speech service. Left out, it is found in the
    voice. `duration` is the length of the mix; left out, it is that of the voice file.
    """

    voice: Path
    beds: tuple[Bed, ...] = ()
    effects: tuple[Effect, ...] = ()
    ducking: Ducking = field(default_factory=Ducking)
    speech: tuple[Span, ...] | None = None
    duration: float | None = None

    @property
    def files(self) -> tuple[Path, ...]:
        """Every file that goes into it."""
        return (self.voice, *(bed.path for bed in self.beds), *(effect.path for effect in self.effects))


@dataclass(frozen=True)
class Mixed:
    """The finished mix, measured. `limited_db` is how far the loudest peak had to be pressed down to fit."""

    loudness: Measure
    speech: tuple[Span, ...]
    limited_db: float


def refuse_to_overwrite(outputs: Iterable[Path], made_of: Iterable[Path]) -> None:
    """Raises when an output is one of the files it is made of, under any name that leads to it, or is named twice."""
    seen: list[Path] = list(made_of)
    for output in outputs:
        for path in seen:
            # A disk that ignores case has one file under two names, which only the disk itself knows.
            if path.resolve() == output.resolve() or (output.exists() and path.exists() and output.samefile(path)):
                raise MixError(f"{output} is one of the files it is made of, or is named twice; nothing was written")
        seen.append(output)


def render(mix: Mix, out: str | Path, *, target_lufs: float = -14.0, true_peak: float = -1.0, stems: str | Path | None = None) -> Mixed:
    """Write the mix. The file is measured after it was written, and is only kept when loudness and peak are right.

    `stems` is a folder that gets voice.wav, bed.wav and effects.wav as they were before the final level.
    """
    target: Path = Path(out)
    stem_files: list[Path] = [] if stems is None else [Path(stems) / name for name in STEMS]
    refuse_to_overwrite([target, *stem_files], mix.files)
    with tempfile.TemporaryDirectory(prefix="voice-bed-mix-") as folder:
        work: Path = Path(folder)
        voice: Media = _sound_of(mix.voice)
        if voice.video is None:
            # A cut-off MP3 decodes without an error. Its missing end would become silence in the mix.
            _check_whole(mix.voice)
        duration: float = mix.duration if mix.duration is not None else voice.duration_seconds or 0.0
        if duration <= 0:
            raise MixError(f"{mix.voice} does not say how long it is; give a duration")
        _plain(voice, work / "voice.wav", length=duration, is_strict=True)
        spoken: Sound = _measured(work / "voice.wav")
        if spoken.loudness.is_silent:
            raise MixError(f"{mix.voice} is silent")
        speech: tuple[Span, ...] = mix.speech if mix.speech is not None else _find_speech(work / "voice.wav", spoken, duration)
        _mix_down(mix, work, duration, spoken.loudness.integrated, speech)
        for stem in stem_files:
            if (work / stem.name).is_file():
                stem.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / stem.name, stem)

        def encode(partial: Path, chain: Sequence[str]) -> None:
            codec: Sequence[str] = CODECS.get(target.suffix.lower(), ("-c:a", "aac", "-b:a", "256k"))
            _ffmpeg("-i", f"file:{work / 'mix.wav'}", "-af", ",".join(chain), "-ar", str(SAMPLE_RATE), *codec, f"file:{partial}")

        loudness, limited_db = _settle(encode, Path(out), _loudness(work / "mix.wav"), target_lufs, true_peak)
        return Mixed(loudness, join_speech(speech, mix.ducking.shortest_gap_seconds), limited_db)


def put_in_video(video: str | Path, sound: str | Path, out: str | Path, *, true_peak: float = -1.0, bitrate: int = 256_000) -> Measure:
    """Copy the picture of `video` untouched and give it `sound`, as long as the picture, encoded as AAC.

    AAC raises peaks, so it is the encoded sound that is measured and brought to the loudness of `sound` with its peaks
    under `true_peak`. The finished file is decoded to the end before it gets its name.
    """
    refuse_to_overwrite([Path(out)], [Path(video), Path(sound)])
    if _probe(Path(video)).video is None:
        raise MixError(f"{video} has no picture")
    before: Measure = _loudness(Path(sound))
    if before.is_silent:
        raise MixError(f"{sound} is silent")

    def encode(partial: Path, chain: Sequence[str]) -> None:
        _ffmpeg(
            *("-i", f"file:{video}", "-i", f"file:{sound}", "-map", "0:V:0", "-map", "1:a:0", "-c:v", "copy"),
            *("-af", ",".join([*chain, "apad"]), "-c:a", "aac", "-b:a", str(bitrate), "-ar", str(SAMPLE_RATE)),
            *("-shortest", "-movflags", "+faststart", f"file:{partial}"),
        )

    return _settle(encode, Path(out), before, before.integrated, true_peak)[0]


def _mix_down(mix: Mix, work: Path, duration: float, voice_lufs: float, speech: Sequence[Span]) -> None:
    """voice.wav, bed.wav and effects.wav, and mix.wav of all three, at the level of the voice."""
    cleared: list[Span] = []
    placed: list[tuple[Path, float, str]] = []
    for index, effect in enumerate(mix.effects):
        if not 0 <= effect.at < duration:
            raise MixError(f"{effect.path} starts at {effect.at:g} s, outside the mix of {duration:g} s")
        sound: Media = _sound_of(effect.path)
        file: Path = work / f"effect-{index}.wav"
        _plain(sound, file, length=None, is_strict=False, gain_db=effect.gain_db)
        placed.append((file, effect.at, "effects"))
        if effect.clears_bed:
            cleared.append(Span(effect.at, effect.at + (_probe(file).duration_seconds or 0.0)))
    for index, bed in enumerate(mix.beds):
        placed.append((_ready_bed(bed, work / f"bed-{index}", duration, voice_lufs, speech, cleared, mix.ducking), bed.start, "bed"))
    parts: list[Path] = [work / "voice.wav"]
    for name in ("bed", "effects"):
        chosen: list[tuple[Path, float]] = [(file, start) for file, start, kind in placed if kind == name]
        if chosen:
            _place(chosen, work / f"{name}.wav", duration)
            parts.append(work / f"{name}.wav")
    _place([(part, 0.0) for part in parts], work / "mix.wav", duration)


def _ready_bed(
    bed: Bed, base: Path, duration: float, voice_lufs: float, speech: Sequence[Span], cleared: Sequence[Span], ducking: Ducking
) -> Path:
    """One bed cut to its place, at its level, with its fades and its ducking."""
    slot: Span = Span(bed.start, duration if bed.end is None else min(bed.end, duration))
    if bed.start < 0 or slot.seconds <= 0:
        raise MixError(f"{bed.path} has no room from {bed.start:g} to {slot.end:g} s")
    if min(bed.fade_in_seconds, bed.fade_out_seconds, bed.offset_seconds) < 0:
        raise MixError(f"{bed.path}: fades and offset are 0 or more")
    cut: Path = base.with_suffix(".cut.wav")
    source: Media = _sound_of(bed.path)
    if source.duration_seconds is not None and bed.offset_seconds >= source.duration_seconds:
        raise MixError(f"{bed.path} is only {source.duration_seconds:.1f} s long, and the offset is {bed.offset_seconds:g} s")
    _plain(source, cut, length=slot.seconds, is_strict=False, offset=bed.offset_seconds, is_looped=True)
    loudness: Measure = _loudness(cut)
    if loudness.is_silent:
        raise MixError(f"{bed.path} is silent where it is used")
    curve: array[float] = gain_curve(
        slot,
        speech=speech,
        cleared=cleared,
        ducking=ducking,
        level_db=voice_lufs - bed.under_voice_db - loudness.integrated,
        fade_in_seconds=bed.fade_in_seconds,
        fade_out_seconds=bed.fade_out_seconds,
    )
    if sys.byteorder == "big":
        curve.byteswap()
    base.with_suffix(".curve").write_bytes(curve.tobytes())
    ready: Path = base.with_suffix(".wav")
    _ffmpeg(
        *("-i", f"file:{cut}", "-f", "f32le", "-ar", str(CURVE_RATE), "-ac", "1", "-i", f"file:{base.with_suffix('.curve')}"),
        *("-filter_complex", f"[1:a]aresample={SAMPLE_RATE},{STEREO[1]}[gain];[0:a][gain]amultiply"),
        *("-t", f"{slot.seconds:.6f}", "-c:a", "pcm_f32le", f"file:{ready}"),
    )
    return ready


def _place(parts: Sequence[tuple[Path, float]], out: Path, duration: float) -> None:
    """Add files up, each from its own start, to one of exactly this length."""
    inputs: list[str] = []
    graph: list[str] = []
    for index, (file, start) in enumerate(parts):
        inputs += ["-i", f"file:{file}"]
        graph.append(f"[{index}:a]adelay=delays={round(start * SAMPLE_RATE)}S:all=1[p{index}]")
    names: str = "".join(f"[p{index}]" for index in range(len(parts)))
    samples: int = round(duration * SAMPLE_RATE)
    graph.append(f"{names}amix=inputs={len(parts)}:duration=longest:normalize=0,apad=whole_len={samples},atrim=end_sample={samples}")
    _ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-c:a", "pcm_f32le", f"file:{out}")


def _settle(
    encode: Callable[[Path, Sequence[str]], None], target: Path, before: Measure, target_lufs: float, true_peak: float
) -> tuple[Measure, float]:
    """Encode, measure and correct until the written file has its loudness and its peak. `encode` gets the filters.

    Peaks that stick out are limited, and the loudness that this costs is made up for in the next round.
    """
    gain: float = target_lufs - before.integrated
    limit: float = true_peak
    partial: Path = target.with_name(f"{target.stem}.partial{target.suffix}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        for _ in range(MOST_ATTEMPTS):
            over: float = before.true_peak + gain - limit
            encode(partial, [volume_filter(gain), *([limiter_filter(limit, SAMPLE_RATE)] if over > 0 else [])])
            after: Measure = _loudness(partial)
            off: float = target_lufs - after.integrated
            if after.true_peak <= true_peak and abs(off) <= LOUDNESS_TOLERANCE_LU:
                _check_whole(partial)
                partial.replace(target)
                return after, max(0.0, round(over, 1))
            if after.true_peak > true_peak:
                limit -= after.true_peak - true_peak + 0.1
            elif off > LOUDNESS_TOLERANCE_LU:
                # Too quiet with room above the peaks: the encoder took less of the headroom this time.
                limit = min(true_peak, limit + (true_peak - after.true_peak) / 2)
            gain += off
        raise MixError(
            f"{target_lufs:g} LUFS with peaks under {true_peak:g} dBTP cannot be reached: "
            f"the last try gave {after.integrated:.1f} LUFS and {after.true_peak:.1f} dBTP"
        )
    finally:
        partial.unlink(missing_ok=True)


def _check_whole(file: Path) -> None:
    """Decode a file to its end. Black, still and silent parts are the business of whoever made them."""
    expected: Expected = Expected(audio="required", most_black_seconds=None, most_still_seconds=None, most_silence_seconds=None)
    try:
        report: Report = check(file, expected)
    except MediaError as error:
        raise MixError(str(error)) from error
    if not report.passed:
        raise MixError(f"{file}: {'; '.join(problem.message for problem in report.problems)}")


def _probe(path: Path) -> Media:
    try:
        return probe(path)
    except MediaError as error:
        raise MixError(str(error)) from error


def _sound_of(path: Path) -> Media:
    media: Media = _probe(path)
    if media.audio is None:
        raise MixError(f"{path} has no sound")
    return media


def _plain(
    media: Media,
    out: Path,
    *,
    length: float | None,
    is_strict: bool,
    gain_db: float = 0.0,
    offset: float = 0.0,
    is_looped: bool = False,
) -> None:
    """The first sound stream as 48 kHz stereo, cut or filled up with silence to `length`."""
    assert media.audio is not None
    steps: list[str] = [f"aresample={SAMPLE_RATE}", STEREO.get(media.audio.channels, "aformat=channel_layouts=stereo")]
    if gain_db:
        steps.append(f"volume={gain_db:g}dB")
    if length is not None:
        samples: int = round(length * SAMPLE_RATE)
        steps += [f"apad=whole_len={samples}", f"atrim=end_sample={samples}"]
    # Errors in music are common and harmless, such as a bad first frame. In the voice they are missing words.
    command: tuple[str, ...] = (
        *(("-xerror",) if is_strict else ()),
        *(("-stream_loop", "-1") if is_looped else ()),
        *(("-ss", f"{offset:.6f}") if offset else ()),
        *("-i", f"file:{media.path}", "-map", f"0:{media.audio.index}", "-af", ",".join(steps)),
        *("-c:a", "pcm_f32le", f"file:{out}"),
    )
    try:
        said: str = _ffmpeg(*command)
    except MixError as error:
        raise MixError(f"{media.path} cannot be read: {error}") from error
    if is_strict and said:
        raise MixError(f"{media.path} is damaged or cut off: {said}")


def _find_speech(voice: Path, spoken: Sound, duration: float) -> tuple[Span, ...]:
    quiet: Sound = _measured(voice, silence_db=spoken.loudness.integrated - SPEECH_FLOOR_DB)
    return speech_between(quiet.silence, duration)


def _measured(path: Path, silence_db: float = -50.0) -> Sound:
    measurement: Measurement = measure(_probe(path), silence_db=silence_db)
    if isinstance(measurement, Damaged) or measurement.sound is None:
        raise MixError(f"{path} could not be measured")
    return measurement.sound


def _loudness(path: Path) -> Measure:
    try:
        return measure_loudness(path)
    except LoudnessError as error:
        raise MixError(str(error)) from error


def _ffmpeg(*arguments: str) -> str:
    """Run ffmpeg and return what it said, which is nothing when all is well."""
    tool: str | None = shutil.which("ffmpeg")
    if tool is None:
        raise MixError("ffmpeg was not found on PATH")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [tool, "-nostdin", "-v", "error", "-y", *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    said: str = done.stderr.strip()[-ERROR_TAIL_CHARACTERS:]
    if done.returncode != 0:
        raise MixError(f"ffmpeg failed: {said}")
    return said
