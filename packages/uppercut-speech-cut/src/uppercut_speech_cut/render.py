"""Makes a cut with ffmpeg, then opens the result and checks it."""

from __future__ import annotations

import json
import subprocess
from array import array
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Final

from uppercut_speech_check import Levels, SpeechCheckError, read_levels

from .cut import Cut, Gap, Piece, SpeechCutError, frame_ms, refuse_to_overwrite

RATE: Final[int] = 48000
SAMPLE_BYTES: Final[int] = 4
JOIN_MS: Final[int] = 20
END_SLACK_MS: Final[int] = 250
"""How far a piece may reach past the end that a recording states. Sound can be a little longer than its file says."""
SEEK_MARGIN_FRAMES: Final[int] = 60
MOST_PIECES_IN_A_RUN: Final[int] = 1000
"""ffmpeg gets the pieces of a run as one argument, and an argument cannot be endless."""
ENCODER: Final[tuple[str, ...]] = ("-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p")
SOUND_ENCODERS: Final[Mapping[str, tuple[str, ...]]] = {
    ".mp4": ("-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"),
    ".mov": ("-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"),
    ".m4a": ("-c:a", "aac", "-b:a", "256k"),
    ".mkv": ("-c:a", "aac", "-b:a", "256k"),
    ".mp3": ("-c:a", "libmp3lame", "-b:a", "256k"),
    ".flac": ("-c:a", "flac"),
    ".wav": ("-c:a", "pcm_s24le"),
}
PICTURE_ENDINGS: Final[frozenset[str]] = frozenset({".mp4", ".mov", ".mkv"})


@dataclass(frozen=True)
class Media:
    """What a recording holds. The size and the frame rate are None without a picture."""

    duration_ms: int
    channels: int
    size: tuple[int, int] | None
    fps: Fraction | None


@dataclass(frozen=True)
class RenderOptions:
    """How a cut is made."""

    fade_ms: int = 6
    """Every piece fades in and out this long, so that no join clicks."""
    loud_join_db: float = -30.0
    """A join louder than this most likely goes through a word."""
    encoder: tuple[str, ...] = ENCODER
    """ffmpeg's arguments for the picture, such as those of a hardware encoder."""
    picture_filter: str | None = None
    """An ffmpeg filter for the picture, such as a crop. It must not change the number of frames."""


DEFAULT_OPTIONS: Final[RenderOptions] = RenderOptions()


@dataclass(frozen=True)
class Rendered:
    """The finished file, after it was opened again and measured."""

    path: Path
    frames: int
    duration_ms: int
    loud_joins_ms: tuple[int, ...]
    """Joins in the result with sound on them: listen to these."""


def read_media(path: Path) -> Media:
    """Reads the length, the channels and the picture of a recording."""
    answer: object = json.loads(_probe(path, ["-show_streams", "-show_format"]))
    streams: list[dict[str, object]] = []
    length: object = None
    if isinstance(answer, dict):
        streams = [stream for stream in answer.get("streams", []) if isinstance(stream, dict)]
        length = answer.get("format", {}).get("duration")
    sound: dict[str, object] | None = next((s for s in streams if s.get("codec_type") == "audio"), None)
    picture: dict[str, object] | None = next(
        (s for s in streams if s.get("codec_type") == "video" and not _is_cover(s)), None
    )
    if length is None:
        raise SpeechCutError(f"{path} has no length")
    return Media(
        round(float(str(length)) * 1000),
        int(str(sound["channels"])) if sound else 0,
        (int(str(picture["width"])), int(str(picture["height"]))) if picture else None,
        _frame_rate(picture) if picture else None,
    )


def render_cut(cut: Cut, sources: Mapping[str, Path], out: Path, options: RenderOptions = DEFAULT_OPTIONS) -> Rendered:
    """Writes the cut to `out`. The ending decides between a video and sound alone.

    Picture and sound are both cut by frame number, so they stay in step. The result is decoded again: its frames are
    counted, its length is compared and every join is measured. `out` only appears when all of that is right.
    """
    media: dict[str, Media] = {}
    for name in {part.source for part in cut.parts if isinstance(part, Piece)}:
        if name not in sources:
            raise SpeechCutError(f"no file was given for {name}")
        refuse_to_overwrite(out, [sources[name]])
        media[name] = read_media(sources[name])
    if not media:
        raise SpeechCutError("the cut has no pieces")
    ending: str = out.suffix.lower()
    if ending not in SOUND_ENCODERS:
        raise SpeechCutError(f"{out}: the ending must be one of {', '.join(SOUND_ENCODERS)}")
    sizes: list[tuple[int, int]] = [found.size for found in media.values() if found.size is not None]
    if ending in PICTURE_ENDINGS and len(sizes) != len(media):
        raise SpeechCutError(f"{out} is a video, and not every recording has a picture")
    _refuse_what_is_not_there(cut, sources, media)

    with TemporaryDirectory(prefix="speech-cut-") as folder:
        work: Path = Path(folder)
        channels: int = min(2, max(1, *(found.channels for found in media.values())))
        sound: Path = work / "sound.f32"
        joins: list[int] = _cut_sound(cut, sources, media, channels, sound, options.fade_ms)
        inputs: list[str] = ["-f", "f32le", "-ar", str(RATE), "-ac", str(channels), "-i", str(sound)]
        if ending in PICTURE_ENDINGS:
            picture: Path = _cut_picture(cut, sources, sizes, work, options)
            inputs += ["-i", str(picture), "-map", "1:v:0", "-map", "0:a:0", "-c:v", "copy"]
        finished: Path = out.with_name(f".{out.stem}.part{out.suffix}")
        try:
            _ffmpeg([*inputs, *SOUND_ENCODERS[ending], f"file:{finished}"])
            result: Rendered = _checked(cut, finished, out, joins, options, has_picture=ending in PICTURE_ENDINGS)
            finished.replace(out)
        finally:
            finished.unlink(missing_ok=True)
    return result


def _refuse_what_is_not_there(cut: Cut, sources: Mapping[str, Path], media: Mapping[str, Media]) -> None:
    """Raises for a piece past the end of its recording, and for a recording whose sound does not decode to its end.

    Both would otherwise be silence in the result, with nothing to say that words are missing.
    """
    for part in cut.parts:
        if isinstance(part, Piece) and frame_ms(part.end - 1, cut.fps) > media[part.source].duration_ms + END_SLACK_MS:
            length: float = media[part.source].duration_ms / 1000
            ends: float = frame_ms(part.end, cut.fps) / 1000
            raise SpeechCutError(f"{sources[part.source]} lasts {length:.2f} s, and the cut goes on to {ends:.2f} s")
    for name, found in media.items():
        if found.channels:
            _read_sound(sources[name])


def _read_sound(path: Path) -> Levels:
    try:
        return read_levels(path)
    except SpeechCheckError as error:
        raise SpeechCutError(str(error)) from error


def lay_over(voice: Path, picture: Path, out: Path, *, picture_sound_db: float | None = None) -> Media:
    """Puts a voice track over a finished picture, which is copied as it is.

    The picture's own sound goes, or stays under the voice at `picture_sound_db`. Raises when the voice is longer than
    the picture.
    """
    below, above = read_media(picture), read_media(voice)
    if below.size is None or above.channels == 0:
        raise SpeechCutError(f"{picture if below.size is None else voice} has nothing to use")
    if out.suffix.lower() not in PICTURE_ENDINGS:
        raise SpeechCutError(f"{out}: the ending must be one of {', '.join(sorted(PICTURE_ENDINGS))}")
    refuse_to_overwrite(out, [voice, picture])
    over: int = above.duration_ms - below.duration_ms
    if over > frame_ms(1, below.fps or Fraction(25)):
        raise SpeechCutError(f"the voice is {over} ms longer than the picture")
    chain: str = "[1:a]aresample=48000,apad[voice]"
    if picture_sound_db is not None and below.channels:
        chain += f";[0:a]aresample=48000,volume={picture_sound_db}dB[under]"
        chain += ";[voice][under]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0[sound]"
    else:
        chain += ";[voice]anull[sound]"
    finished: Path = out.with_name(f".{out.stem}.part{out.suffix}")
    command: list[str] = [
        "-i",
        f"file:{picture}",
        "-i",
        f"file:{voice}",
        "-filter_complex",
        chain,
        "-map",
        "0:v:0",
        "-map",
        "[sound]",
    ]
    command += ["-c:v", "copy", *SOUND_ENCODERS[out.suffix.lower()], "-t", f"{below.duration_ms / 1000:.3f}"]
    try:
        said: str = _ffmpeg([*command, f"file:{finished}"])
        # The picture is copied and not decoded. A film that is cut off is copied as far as it goes, with exit code 0.
        if said:
            raise SpeechCutError(f"{picture} is damaged or cut off: {said[-1500:]}")
        finished.replace(out)
    finally:
        finished.unlink(missing_ok=True)
    return read_media(out)


def _cut_sound(
    cut: Cut, sources: Mapping[str, Path], media: Mapping[str, Media], channels: int, out: Path, fade_ms: int
) -> list[int]:
    """Writes the sound of the cut as raw samples, and returns the times of its joins.

    Every edge is the sample of its frame counted from the start, never from the piece before it, so rounding cannot add
    up. Missing sound is silent.
    """
    step: int = SAMPLE_BYTES * channels
    fade: int = RATE * fade_ms // 1000
    raw: dict[str, Path] = {}
    joins: list[int] = []
    for name, found in media.items():
        raw[name] = out.with_name(f"source-{len(raw)}.f32")
        if found.channels:
            samples: list[str] = ["-af", f"aresample={RATE}:async=1:first_pts=0", "-ac", str(channels), "-f", "f32le"]
            _ffmpeg(["-i", f"file:{sources[name]}", "-map", "0:a:0", *samples, str(raw[name])])
        else:
            raw[name].touch()
    with out.open("wb") as file:
        for at, part in cut.placed():
            if at:
                joins.append(frame_ms(at, cut.fps))
            count: int = _sample(at + part.frames, cut.fps) - _sample(at, cut.fps)
            if isinstance(part, Gap):
                _write_silence(file, count * step)
                continue
            with raw[part.source].open("rb") as recording:
                recording.seek(_sample(part.start, cut.fps) * step)
                for block in _faded(recording, count, min(fade, count // 2), channels):
                    file.write(block)
    return joins


def _faded(recording: IO[bytes], count: int, fade: int, channels: int) -> Iterator[bytes]:
    """Reads one piece, with a straight fade at both ends."""
    step: int = SAMPLE_BYTES * channels
    yield _ramp(_read(recording, fade * step), channels, rises=True)
    left: int = count - 2 * fade
    while left:
        block: int = min(left, RATE)
        yield _read(recording, block * step)
        left -= block
    yield _ramp(_read(recording, fade * step), channels, rises=False)


def _read(recording: IO[bytes], size: int) -> bytes:
    return recording.read(size).ljust(size, b"\0")


def _ramp(data: bytes, channels: int, *, rises: bool) -> bytes:
    samples: array[float] = array("f", data)
    count: int = len(samples) // channels
    for index in range(len(samples)):
        place: int = index // channels
        samples[index] *= (place if rises else count - 1 - place) / count
    return samples.tobytes()


def _write_silence(file: IO[bytes], size: int) -> None:
    block: bytes = bytes(min(size, 1 << 20))
    for start in range(0, size, 1 << 20):
        file.write(block[: size - start])


def _sample(frame: int, fps: Fraction) -> int:
    return round(frame * RATE / fps)


def _cut_picture(
    cut: Cut, sources: Mapping[str, Path], sizes: Sequence[tuple[int, int]], work: Path, options: RenderOptions
) -> Path:
    """Writes the picture of the cut. Pieces that follow each other in one recording are read in one go."""
    if len(set(sizes)) != 1 and options.picture_filter is None:
        raise SpeechCutError("the recordings have different sizes: give a picture_filter that makes them the same")
    runs: list[list[Piece] | Gap] = []
    for part in cut.parts:
        last: list[Piece] | Gap | None = runs[-1] if runs else None
        if isinstance(part, Gap):
            runs.append(part)
        elif isinstance(last, list) and _follows(last, part):
            last.append(part)
        else:
            runs.append([part])
    encode: list[str] = ["-an", "-fps_mode", "passthrough", *options.encoder]
    files: list[Path] = [work / f"run-{number:05d}.mp4" for number in range(len(runs))]
    for run, file in zip(runs, files, strict=True):
        if isinstance(run, list):
            _read_run(run, sources[run[0].source], cut.fps, options.picture_filter, [*encode, str(file)])
    pattern: Path = next(file for run, file in zip(runs, files, strict=True) if isinstance(run, list))
    for run, file in zip(runs, files, strict=True):
        if isinstance(run, Gap):  # A blackened frame of a real piece has the same size, shape and colours as the rest.
            black: str = f"select='eq(n,0)',drawbox=color=black:t=fill,tpad=stop_mode=clone:stop={run.frames - 1}"
            black += f",{_numbered(cut.fps)}"
            _ffmpeg(["-i", str(pattern), "-vf", black, "-frames:v", str(run.frames), *encode, str(file)])
    if len(files) == 1:
        return files[0]
    listing: Path = work / "runs.txt"
    # Bare names next to the list, so that no path has to be quoted. The lengths are given because some versions of ffmpeg
    # round the one in the file to a millisecond. Each is the difference of two rounded ends, so nothing adds up.
    lengths: list[str] = []
    ends: int = 0
    for run in runs:
        starts: int = _microseconds(ends, cut.fps)
        ends += run.frames if isinstance(run, Gap) else sum(piece.frames for piece in run)
        lengths.append(f"{(_microseconds(ends, cut.fps) - starts) / 1_000_000:.6f}")
    entries: Iterator[str] = (f"file '{file.name}'\nduration {length}\n" for file, length in zip(files, lengths, strict=True))
    listing.write_text("".join(entries), encoding="utf-8")
    joined: Path = work / "picture.mp4"
    headers: set[str] = {
        _probe(file, ["-show_data_hash", "md5", "-show_entries", "stream=extradata_hash"]) for file in files
    }
    # Runs that were encoded differently cannot share one header, so then the whole picture is encoded once more.
    how: list[str] = ["-c", "copy"] if len(headers) == 1 else encode
    _ffmpeg(["-f", "concat", "-i", str(listing), *how, str(joined)])
    return joined


def _microseconds(frames: int, fps: Fraction) -> int:
    return round(frames * 1_000_000 / fps)


def _follows(run: Sequence[Piece], piece: Piece) -> bool:
    last: Piece = run[-1]
    return last.source == piece.source and last.end <= piece.start and len(run) < MOST_PIECES_IN_A_RUN


def _read_run(
    run: Sequence[Piece], source: Path, fps: Fraction, picture_filter: str | None, output: Sequence[str]
) -> None:
    """Encodes the frames of some pieces of one recording, by frame number on the clock of the cut."""
    skipped: int = max(0, run[0].start - SEEK_MARGIN_FRAMES)
    wanted: str = _sum([f"between(n,{piece.start - skipped},{piece.end - 1 - skipped})" for piece in run])
    # `fps` puts a frame on every tick from the start on, also when the recording drops or varies them.
    chain: list[str] = [f"fps={fps}:start_time=0", "tpad=stop_mode=clone:stop_duration=1", f"select='{wanted}'"]
    chain += [_numbered(fps), *([picture_filter] if picture_filter else [])]
    seek: list[str] = ["-ss", f"{float(skipped / fps):.6f}"] if skipped else []
    frames: int = sum(piece.frames for piece in run)
    _ffmpeg([*seek, "-i", f"file:{source}", "-map", "0:v:0", "-vf", ",".join(chain), "-frames:v", str(frames), *output])


def _sum(terms: Sequence[str]) -> str:
    """Terms added up in pairs of pairs. ffmpeg 9 refuses an expression that nests too deep, and a plain sum of a hundred
    terms does."""
    if len(terms) == 1:
        return terms[0]
    half: int = len(terms) // 2
    return f"({_sum(terms[:half])}+{_sum(terms[half:])})"


def _numbered(fps: Fraction) -> str:
    """The filter that shows frame n at n frames, in whole numbers so that no time is rounded."""
    return f"settb={1 / fps},setpts=N"


def _checked(
    cut: Cut, file: Path, out: Path, joins: Sequence[int], options: RenderOptions, *, has_picture: bool
) -> Rendered:
    if has_picture:
        answer: str = _probe(
            file, ["-select_streams", "v:0", "-count_frames", "-show_entries", "stream=nb_read_frames"]
        )
        counted: int = int(json.loads(answer)["streams"][0]["nb_read_frames"])
        if counted != cut.frames:
            raise SpeechCutError(f"{out} came out with {counted} frames instead of {cut.frames}")
    try:
        levels: Levels = read_levels(file)
    except SpeechCheckError as error:
        raise SpeechCutError(f"the sound of {out} cannot be read back: {error}") from error
    if abs(levels.duration_ms - cut.duration_ms) > 60:
        raise SpeechCutError(f"the sound of {out} is {levels.duration_ms} ms long instead of {cut.duration_ms}")
    loud: list[int] = [at for at in joins if levels.loudest(at - JOIN_MS, at + JOIN_MS) > options.loud_join_db]
    return Rendered(out, cut.frames, cut.duration_ms, tuple(loud))


def _frame_rate(picture: Mapping[str, object]) -> Fraction | None:
    """The steady frame rate, or for a recording with varying frames the usual rate nearest to its average."""
    steady, average = (_fraction(picture.get(key)) for key in ("r_frame_rate", "avg_frame_rate"))
    if average is None or (steady is not None and abs(steady - average) < Fraction(1, 20)):
        return steady
    usual: list[Fraction] = [Fraction(rate) for rate in (24, 25, 30, 50, 60, 120)]
    usual += [Fraction(rate * 1000, 1001) for rate in (24, 30, 60, 120)]
    return min(usual, key=lambda rate: abs(rate - average))


def _fraction(value: object) -> Fraction | None:
    top, _, bottom = str(value).partition("/")
    return Fraction(int(top), int(bottom)) if top.isdigit() and bottom.isdigit() and int(top) and int(bottom) else None


def _is_cover(stream: Mapping[str, object]) -> bool:
    """A cover picture inside a sound file is not a video."""
    marks: object = stream.get("disposition")
    return isinstance(marks, dict) and marks.get("attached_pic") == 1


def _probe(path: Path, what: Sequence[str]) -> str:
    if not path.is_file():
        raise SpeechCutError(f"{path} does not exist")
    # The file: prefix keeps a name such as "take 1:2.wav" or "-take.wav" from being read as an address or an option.
    return _run(["ffprobe", "-v", "error", *what, "-of", "json", f"file:{path}"]).stdout


def _ffmpeg(arguments: Sequence[str]) -> str:
    """Runs ffmpeg and returns what it said, which is nothing when all is well."""
    return _run(["ffmpeg", "-nostdin", "-v", "error", "-y", *arguments]).stderr.strip()


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    try:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except FileNotFoundError as error:
        raise SpeechCutError(f"{command[0]} is not on PATH") from error
    if done.returncode != 0:
        raise SpeechCutError(f"{command[0]} failed: {done.stderr.strip()[-1500:]}")
    return done
