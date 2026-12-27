"""Video files with transparency: writing them through ffmpeg, and making sure that the transparency is in them."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Final, Literal, NoReturn, TypeAlias

import numpy as np
from uppercut_rawvideo_decoder import DecodeError, Frame, RawVideoDecoder

from .pixels import Color, MatteError, Picture, difference_matte, recomposite_error

Kind: TypeAlias = Literal["prores4444", "vp9", "ffv1", "png", "preview"]
KIND_OF_SUFFIX: Final[dict[str, Kind]] = {
    ".mov": "prores4444",
    ".webm": "vp9",
    ".mkv": "ffv1",
    ".png": "png",
    ".mp4": "preview",
}
ERROR_TAIL_BYTES: Final[int] = 4096
ALPHA_SLACK: Final[int] = 12
CHECKED_LINES: Final[int] = 540
CHECKER_SQUARE: Final[int] = 32

# Color goes from RGB to YUV with the BT.709 matrix, and the file says so. Left alone, ffmpeg takes the BT.601 matrix
# and writes no tag, and an editor that then assumes BT.709 for HD shows other colors.
TAG_709: Final[str] = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
TO_709: Final[str] = "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int+bicubic,format={}"


class AlphaFileError(RuntimeError):
    """A video with transparency could not be written, or a file does not hold what it should."""


@dataclass(frozen=True)
class Output:
    """One file to write. Its kind follows from the suffix.

    .mov is ProRes 4444, .webm VP9 with alpha, .mkv lossless FFV1, .png a numbered row of pictures (the name needs a
    pattern such as frame%05d.png), and .mp4 an H.264 preview over a checkerboard, which has no transparency.
    """

    path: Path
    size: tuple[int, int] | None = None
    fps: Fraction | None = None
    scale_flags: str = "lanczos"
    crf: int = 18

    @property
    def kind(self) -> Kind:
        kind: Kind | None = KIND_OF_SUFFIX.get(self.path.suffix.lower())
        if kind is None:
            raise AlphaFileError(f"{self.path}: use {', '.join(KIND_OF_SUFFIX)}")
        if kind == "png" and "%" not in self.path.name:
            raise AlphaFileError(f"{self.path}: a row of pictures needs a number in its name, such as frame%05d.png")
        return kind

    def numbered(self, number: int) -> Path:
        """One picture of a row."""
        try:
            return self.path.with_name(self.path.name % number)
        except (TypeError, ValueError) as error:
            raise AlphaFileError(f"{self.path}: the number in the name is not one such as %05d") from error


@dataclass(frozen=True)
class AlphaFacts:
    """What the transparency of a decoded file is like. Alpha is 0 to 255."""

    codec: str
    pixel_format: str
    frames: int
    lowest: int
    highest: int
    has_soft_edges: bool


class AlphaWriter:
    """Writes straight RGBA frames into one file.

    The file gets its name only when ffmpeg has finished without an error. Until then it is called .partial, and it is
    deleted when something goes wrong.
    """

    def __init__(self, output: Output, size: tuple[int, int], frame_rate: Fraction | int) -> None:
        self.output: Final[Output] = output
        self.frames: int = 0
        self._size: Final[tuple[int, int]] = size
        # A row of pictures has no single file to rename.
        self._partial: Final[Path] = (
            output.path if output.kind == "png" else output.path.with_name(f"{output.path.stem}.partial{output.path.suffix}")
        )
        self._command: Final[list[str]] = [
            *(_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba"),
            *("-s", f"{size[0]}x{size[1]}", "-framerate", str(Fraction(frame_rate)), "-i", "-"),
            *_encoding(output, size, Fraction(frame_rate)),
            f"file:{self._partial}",
        ]
        self._process: subprocess.Popen[bytes] | None = None
        self._log: BinaryIO | None = None

    def __enter__(self) -> AlphaWriter:
        self.output.path.parent.mkdir(parents=True, exist_ok=True)
        self._log = tempfile.TemporaryFile()
        self._process = subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._log)
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        assert self._process is not None and self._process.stdin is not None and self._log is not None
        try:
            if kind is not None:
                self._process.kill()
            # When ffmpeg is gone already, its exit code tells why.
            with suppress(OSError):
                self._process.stdin.close()
            code: int = self._process.wait()
            if kind is None and code != 0:
                raise self._failure()
            if kind is None and self.frames == 0:
                raise AlphaFileError(f"{self.output.path}: no frames were written")
            if kind is None and self._partial != self.output.path:
                self._partial.replace(self.output.path)
        finally:
            if self._partial != self.output.path:
                self._partial.unlink(missing_ok=True)
            self._log.close()

    def write(self, frame: Picture) -> None:
        """Add one frame of straight RGBA."""
        if self._process is None or self._process.stdin is None or self._process.stdin.closed:
            raise RuntimeError("write the frames inside a with block")
        if frame.shape != (self._size[1], self._size[0], 4) or frame.dtype != np.uint8:
            raise ValueError(f"a frame is {self._size[1]} x {self._size[0]} x 4 with 8 bits, not {frame.shape} {frame.dtype}")
        try:
            self._process.stdin.write(np.ascontiguousarray(frame).data)
        except OSError as error:
            self._process.wait()
            raise self._failure() from error
        self.frames += 1

    def _failure(self) -> AlphaFileError:
        assert self._log is not None and self._process is not None
        end: int = self._log.seek(0, 2)
        self._log.seek(max(0, end - ERROR_TAIL_BYTES))
        said: str = self._log.read().decode("utf-8", "replace").strip()
        return AlphaFileError(
            f"{self.output.path}: ffmpeg stopped with exit code {self._process.returncode} after {self.frames} frames\n{said}"
        )


def refuse_to_overwrite(outputs: Iterable[Path], made_of: Iterable[Path]) -> None:
    """Raises when an output is one of the files it is made of, under any name that leads to it, or is named twice."""
    seen: list[Path] = list(made_of)
    for output in outputs:
        for path in seen:
            # A disk that ignores case has one file under two names, which only the disk itself knows.
            if path.resolve() == output.resolve() or (output.exists() and path.exists() and output.samefile(path)):
                raise AlphaFileError(f"{output} is one of the files it is made of, or is named twice; nothing was written")
        seen.append(output)


def matte_videos(
    passes: Sequence[tuple[Path, Color]],
    outputs: Sequence[Output],
    *,
    skip_frames: int = 0,
    snap: float = 0.0,
    most_error: float | None = 12.0,
) -> int:
    """Pull the transparency out of the same video rendered over two or more backgrounds. Returns the frame count.

    It stops at the first frame whose matte, laid back over the backgrounds, is more than `most_error` off, because
    then the passes do not show the same thing. Passes of different length are an error too. Every output is decoded
    again to see that all frames and the transparency are in it, and one that fails that is deleted.
    """
    if not outputs:
        raise ValueError("there is no output")
    refuse_to_overwrite([output.path for output in outputs], [path for path, _ in passes])
    for output in outputs:
        if output.kind == "png" and output.numbered(1).exists():
            raise AlphaFileError(f"{output.numbered(1)} is there already; old pictures would mix with the new ones")
    backgrounds: list[Color] = [background for _, background in passes]
    lowest: int = 255
    highest: int = 0
    with ExitStack() as stack:
        videos: list[RawVideoDecoder] = [stack.enter_context(RawVideoDecoder(path, start_frame=skip_frames)) for path, _ in passes]
        rate: Fraction | None = videos[0].frame_rate
        if rate is None:
            raise MatteError(f"{passes[0][0]} does not say its frame rate")
        if len({video.size for video in videos}) > 1:
            raise MatteError(f"the passes differ in size: {', '.join('{}x{}'.format(*video.size) for video in videos)}")
        writers: list[AlphaWriter] = [stack.enter_context(AlphaWriter(output, videos[0].size, rate)) for output in outputs]
        count: int = 0
        while True:
            frames: list[Picture] = [frame for video in videos if (frame := _next(video)) is not None]
            if not frames:
                break
            if len(frames) < len(videos):
                raise MatteError(f"the passes differ in length: one ends after {count} frames, another goes on")
            matte: Picture = difference_matte(frames, backgrounds, snap=snap)
            # A share of the pixels is enough for this, and on a large picture all of them take longer than the matte.
            step: int = max(1, min(matte.shape[:2]) // CHECKED_LINES)
            error: float = recomposite_error(matte[::step, ::step], [frame[::step, ::step] for frame in frames], backgrounds)
            if most_error is not None and error > most_error:
                raise MatteError(
                    f"frame {count + skip_frames} does not fit together (off by {error:.0f} of 255, the limit is {most_error:g}): "
                    "the passes are not the same frame or place, a background is not flat, or a large glow adds its light"
                )
            for writer in writers:
                writer.write(matte)
            lowest = min(lowest, int(matte[..., 3].min()))
            highest = max(highest, int(matte[..., 3].max()))
            count += 1
    for output in outputs:
        if output.kind != "preview":
            _verify(output, count, rate, lowest, highest)
    return count


def check_alpha(path: str | Path) -> AlphaFacts:
    """Decode a file and look at its transparency. Raises AlphaFileError when it is opaque, or clear, everywhere."""
    file: Path = Path(path)
    codec, pixel_format = _stream(file)
    # ffmpeg's own VP8 and VP9 decoders pass over the transparency without a word. Those of libvpx read it.
    decoder: dict[str, tuple[str, ...]] = {"vp9": ("-c:v", "libvpx-vp9"), "vp8": ("-c:v", "libvpx")}
    frames: int = 0
    lowest: int = 255
    highest: int = 0
    is_soft: bool = False
    try:
        with RawVideoDecoder(file, pixel_format="rgba", input_args=decoder.get(codec, ())) as video:
            for frame in video:
                alpha: Frame = frame[..., 3]
                frames += 1
                lowest = min(lowest, int(alpha.min()))
                highest = max(highest, int(alpha.max()))
                is_soft = is_soft or bool(((alpha > 8) & (alpha < 247)).any())
    except DecodeError as error:
        raise AlphaFileError(f"{file} cannot be read to its end: {error}") from error
    if lowest == 255:
        hint: str = ", or this ffmpeg is older than 7.1 and passes over the transparency of HEVC" if codec == "hevc" else ""
        raise AlphaFileError(f"{file} has no transparency: it is {codec} {pixel_format}, and every pixel is opaque{hint}")
    if highest == 0:
        raise AlphaFileError(f"{file} is transparent everywhere, so there is no picture to see")
    return AlphaFacts(codec, pixel_format, frames, lowest, highest, is_soft)


def _verify(output: Output, count: int, rate: Fraction, lowest: int, highest: int) -> None:
    """The file must hold every frame, and its alpha must reach as low and as high as what was written."""
    if output.kind == "png":
        missing: list[int] = [number for number in range(1, count + 1) if not output.numbered(number).is_file()]
        if missing and output.fps is None:
            raise AlphaFileError(f"{output.path}: picture {missing[0]} of {count} is missing")
        return
    try:
        facts: AlphaFacts = check_alpha(output.path)
        wanted: float = count if output.fps is None else count * float(output.fps / rate)
        if abs(facts.frames - wanted) >= (1 if output.fps is None else 2):
            raise AlphaFileError(f"{output.path} has {facts.frames} frames, and {wanted:g} were written")
        # Scaling blends the extremes of a thin shape, so only an unscaled file has to reach them.
        slack: int = ALPHA_SLACK if output.size is None else 128
        if facts.lowest > lowest + slack or facts.highest < highest - slack:
            raise AlphaFileError(f"{output.path}: alpha goes from {facts.lowest} to {facts.highest}, and {lowest} to {highest} was written")
    except AlphaFileError:
        output.path.unlink(missing_ok=True)
        raise


def _encoding(output: Output, size: tuple[int, int], rate: Fraction) -> list[str]:
    """The filters and the encoder of one output."""
    steps: list[str] = [] if output.fps is None else [f"fps={output.fps}"]
    if output.size is not None and output.size != size:
        # Weighted with alpha while it is scaled, so the black of clear pixels does not get into soft edges.
        scale: str = f"scale={output.size[0]}:{output.size[1]}:flags={output.scale_flags}"
        steps += ["format=gbrap16le", "premultiply=inplace=1", scale, "unpremultiply=inplace=1"]
    kind: Kind = output.kind
    match kind:
        case "prores4444":
            steps += [TO_709.format("yuva444p10le"), TAG_709]
            codec: list[str] = ["-c:v", "prores_ks", "-profile:v", "4444", "-alpha_bits", "16", "-vendor", "apl0"]
        case "vp9":
            steps += [TO_709.format("yuva420p"), TAG_709]
            # An alternate reference frame would drop the transparency.
            codec = ["-c:v", "libvpx-vp9", "-crf", str(output.crf), "-b:v", "0", "-row-mt", "1", "-auto-alt-ref", "0"]
        case "ffv1":
            steps += ["format=bgra"]
            codec = ["-c:v", "ffv1", "-level", "3", "-g", "1", "-slicecrc", "1"]
        case "png":
            steps += ["format=rgba"]
            codec = ["-c:v", "png", "-start_number", "1", "-f", "image2"]
        case "preview":
            return _preview(steps, output, output.size or size, output.fps or rate)
        case _:
            _never(kind)
    return ["-vf", ",".join(steps), *codec]


def _never(kind: NoReturn) -> NoReturn:
    raise AssertionError(kind)


def _preview(steps: Sequence[str], output: Output, size: tuple[int, int], rate: Fraction) -> list[str]:
    # One picture of the board stands behind every frame. An endless board under `overlay=shortest=1` does the same, but
    # ffmpeg 7.1 then leaves out the last frame.
    board: str = (
        f"color=c=gray:s={size[0]}x{size[1]}:r={rate},trim=end_frame=1,format=gray,"
        f"geq=lum='if(mod(floor(X/{CHECKER_SQUARE})+floor(Y/{CHECKER_SQUARE}),2),150,95)',format=gbrp[board]"
    )
    graph: str = (
        f"{board};[0:v]{','.join([*steps, 'format=gbrap'])},split[both][alpha];"
        "[both]format=gbrp[art];[alpha]alphaextract,negate,format=gbrp[clear];"
        f"[art][board][clear]maskedmerge,{TO_709.format('yuv420p')},{TAG_709}"
    )
    return ["-filter_complex", graph, "-c:v", "libx264", "-crf", str(output.crf), "-movflags", "+faststart"]


def _next(video: RawVideoDecoder) -> Picture | None:
    frame: Picture | None = next((frame.astype(np.uint8, copy=False) for frame in video), None)
    return frame


def _stream(file: Path) -> tuple[str, str]:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [
            *(_tool("ffprobe"), "-v", "error", "-select_streams", "V:0"),
            *("-show_entries", "stream=codec_name,pix_fmt", "-of", "json", f"file:{file}"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    answer: object = json.loads(done.stdout) if done.returncode == 0 else None
    streams: object = answer.get("streams") if isinstance(answer, dict) else None
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise AlphaFileError(f"{file} is not a video that can be read: {done.stderr.strip()[-ERROR_TAIL_BYTES:]}")
    return str(streams[0].get("codec_name")), str(streams[0].get("pix_fmt"))


def _tool(name: str) -> str:
    found: str | None = shutil.which(name)
    if found is None:
        raise AlphaFileError(f"{name} was not found on PATH")
    return found
