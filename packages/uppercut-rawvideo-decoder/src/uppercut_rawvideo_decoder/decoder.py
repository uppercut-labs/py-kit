"""The decoder: one ffmpeg process that writes raw frames into a pipe."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Final, Literal, NamedTuple, TypeAlias

import numpy as np
from numpy.typing import NDArray

PixelFormat: TypeAlias = Literal[
    "gray", "gray16le", "rgb24", "bgr24", "rgb48le", "rgba", "bgra", "rgba64le", "yuv444p",
]  # fmt: skip
Frame: TypeAlias = NDArray[np.uint8 | np.uint16]

ERROR_TAIL_BYTES: Final[int] = 4096
DIMENSIONS: Final[re.Pattern[str]] = re.compile(r"^#dimensions 0: (\d+)x(\d+)$", re.MULTILINE)


class _Layout(NamedTuple):
    """How ffmpeg writes a frame of a pixel format."""

    channels: int
    sample_bytes: Literal[1, 2]
    is_planar: bool

    def shape(self, size: tuple[int, int]) -> tuple[int, ...]:
        width, height = size
        if self.channels == 1:
            return height, width
        return (self.channels, height, width) if self.is_planar else (height, width, self.channels)


LAYOUTS: Final[Mapping[PixelFormat, _Layout]] = {
    "gray": _Layout(1, 1, False),
    "gray16le": _Layout(1, 2, False),
    "rgb24": _Layout(3, 1, False),
    "bgr24": _Layout(3, 1, False),
    "rgb48le": _Layout(3, 2, False),
    "rgba": _Layout(4, 1, False),
    "bgra": _Layout(4, 1, False),
    "rgba64le": _Layout(4, 2, False),
    "yuv444p": _Layout(3, 1, True),
}


class DecodeError(RuntimeError):
    """The video could not be read, or not to the end. `frames` is how many came out before that."""

    def __init__(self, message: str, *, frames: int = 0) -> None:
        super().__init__(message)
        self.frames: int = frames


class RawVideoDecoder:
    """A video's frames, one numpy array after the other.

        with RawVideoDecoder("in.mp4") as video:
            for frame in video:  # height x width x 3, uint8
                ...

    Every stored frame comes out once, also when the frame rate varies, unless `fps` asks for an even pace. When the
    loop has gone through all frames, ffmpeg has read the file to the end without an error; otherwise DecodeError is
    raised. Leaving the block early stops ffmpeg and is not an error.

    Args:
        path: The video file.
        pixel_format: What a frame holds. "gray" gives height x width, the RGB kinds height x width x channels, and
            "yuv444p" 3 x height x width. The 16-bit kinds give uint16.
        size: (width, height) to scale to. Left out, it is the size of the picture as it is shown.
        fps: Repeat or drop frames for this constant rate.
        start_frame: Skip this many frames. Exact, and everything before is still decoded.
        start_seconds: Jump to this time. Fast on long files. Not together with `start_frame`.
        count: Stop after this many frames. Fewer is an error.
        filters: ffmpeg filters that run before `fps` and `size`, such as "crop=640:360:0:0".
        input_args: ffmpeg options for the input, such as ["-c:v", "libvpx-vp9"].
        scale_flags: How ffmpeg scales: "bicubic", "lanczos", "area", "neighbor".
        creation_flags: Windows only: flags for the ffmpeg process, to hide its window or lower its priority.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        pixel_format: PixelFormat = "rgb24",
        size: tuple[int, int] | None = None,
        fps: Fraction | int | None = None,
        start_frame: int = 0,
        start_seconds: float = 0.0,
        count: int | None = None,
        filters: Sequence[str] = (),
        input_args: Sequence[str] = (),
        scale_flags: str = "bicubic",
        creation_flags: int = 0,
    ) -> None:
        if start_frame < 0 or start_seconds < 0:
            raise ValueError("a start is 0 or more")
        if start_frame and start_seconds:
            raise ValueError("give start_frame or start_seconds, not both")
        if count is not None and count < 1:
            raise ValueError("count is 1 or more")
        if fps is not None and fps <= 0:
            raise ValueError("fps is more than 0")
        if size is not None and min(size) < 1:
            raise ValueError("size is 1x1 or more")
        self.path: Final[Path] = Path(path)
        self.count: Final[int | None] = count
        self.frames: int = 0
        self._layout: Final[_Layout] = LAYOUTS[pixel_format]
        self._pixel_format: Final[PixelFormat] = pixel_format
        self._creation_flags: Final[int] = creation_flags
        self._process: subprocess.Popen[bytes] | None = None
        self._pipe: io.BufferedReader | None = None
        self._log: BinaryIO | None = None
        self._is_whole: bool = False
        if not self.path.is_file():
            raise DecodeError(f"{self.path} is not a file")
        # The file: prefix keeps a name with a colon or a leading dash from being read as an address or an option.
        self._input: Final[tuple[str, ...]] = (
            *input_args,
            *(("-ss", f"{start_seconds:.6f}") if start_seconds else ()),
            "-i",
            f"file:{self.path}",
        )
        self.size: Final[tuple[int, int]] = size or self._shown_size(filters)
        self.frame_rate: Final[Fraction | None] = Fraction(fps) if fps is not None else self._stored_rate()
        self._filters: Final[tuple[str, ...]] = (
            *((f"trim=start_frame={start_frame}", "setpts=PTS-STARTPTS") if start_frame else ()),
            *filters,
            *((f"fps={Fraction(fps)}",) if fps is not None else ()),
            # Always there, so that a stream that changes its size half way still gives frames of one size.
            f"scale={self.size[0]}:{self.size[1]}:flags={scale_flags}",
        )

    @property
    def command(self) -> list[str]:
        """The ffmpeg command that runs."""
        return [
            *(_tool("ffmpeg"), "-nostdin", "-v", "error", "-xerror"),
            *self._input,
            *("-map", "0:V:0", "-vf", ",".join(self._filters), "-fps_mode", "passthrough"),
            *(("-frames:v", str(self.count)) if self.count is not None else ()),
            *("-f", "rawvideo", "-pix_fmt", self._pixel_format, "-"),
        ]

    def __enter__(self) -> RawVideoDecoder:
        if self._process is not None:
            raise RuntimeError("a RawVideoDecoder reads its file once; make another one")
        # ffmpeg's messages go to a file. In a pipe that nobody reads they would block ffmpeg once it is full.
        self._log = tempfile.TemporaryFile()
        self._process = subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=self._log, creationflags=self._creation_flags)
        assert isinstance(self._process.stdout, io.BufferedReader)
        self._pipe = self._process.stdout
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        try:
            if kind is None and self.frames == self.count and not self._is_whole:
                self._finish()
        finally:
            self._stop()

    def __iter__(self) -> Iterator[Frame]:
        return self

    def __next__(self) -> Frame:
        if self._is_whole:
            raise StopIteration
        if self._pipe is None or self._pipe.closed:
            raise RuntimeError("read the frames inside a with block")
        if self.frames == self.count:
            self._finish()
            raise StopIteration
        frame: Frame = np.empty(self._layout.shape(self.size), np.uint8 if self._layout.sample_bytes == 1 else np.dtype("<u2"))
        got: int = _fill(self._pipe, memoryview(frame).cast("B"))
        if got == frame.nbytes:
            self.frames += 1
            return frame
        if got:
            raise self._failure(f"it ends inside frame {self.frames}")
        self._finish()
        raise StopIteration

    def _finish(self) -> None:
        """Make sure that ffmpeg came to its end by itself, with nothing to report and as many frames as asked for."""
        assert self._process is not None and self._pipe is not None
        if self._pipe.read(1):
            raise self._failure("ffmpeg gave more data than the frames hold")
        code: int = self._process.wait()
        if code != 0 or self._messages():
            raise self._failure(f"it is damaged or cut off (ffmpeg exit code {code})")
        if self.frames == 0:
            raise self._failure("it has no frames there")
        if self.count is not None and self.frames < self.count:
            raise self._failure(f"it has only {self.frames} of the {self.count} frames that were asked for")
        self._is_whole = True

    def _failure(self, what: str) -> DecodeError:
        messages: str = self._messages()
        details: str = f"\n{messages}" if messages else ""
        return DecodeError(f"{self.path}: {what}, after {self.frames} frames{details}", frames=self.frames)

    def _messages(self) -> str:
        assert self._log is not None
        end: int = self._log.seek(0, 2)
        self._log.seek(max(0, end - ERROR_TAIL_BYTES))
        return self._log.read().decode("utf-8", "replace").strip()

    def _stop(self) -> None:
        """End ffmpeg, whatever it is doing, and close what belongs to it."""
        if self._process is not None and self._pipe is not None:
            if self._process.poll() is None:
                self._process.kill()
            self._pipe.close()
            self._process.wait()
        if self._log is not None:
            self._log.close()

    def _shown_size(self, filters: Sequence[str]) -> tuple[int, int]:
        """The size of the first frame as ffmpeg gives it, so after rotation and after the caller's filters."""
        done: subprocess.CompletedProcess[str] = self._run(
            [
                *(_tool("ffmpeg"), "-nostdin", "-v", "error"),
                *self._input,
                *("-map", "0:V:0", "-vf", ",".join([*filters, "null"]), "-frames:v", "1", "-f", "framecrc", "-"),
            ]
        )
        found: re.Match[str] | None = DIMENSIONS.search(done.stdout)
        if done.returncode != 0 or found is None:
            raise DecodeError(f"{self.path}: no frame could be read\n{done.stderr.strip()[-ERROR_TAIL_BYTES:]}")
        return int(found.group(1)), int(found.group(2))

    def _stored_rate(self) -> Fraction | None:
        """The average rate that the file gives, or None when it gives none."""
        done: subprocess.CompletedProcess[str] = self._run(
            [
                *(_tool("ffprobe"), "-v", "error", "-select_streams", "V:0"),
                *("-show_entries", "stream=avg_frame_rate", "-of", "default=noprint_wrappers=1:nokey=1", f"file:{self.path}"),
            ]
        )
        top, _, bottom = done.stdout.partition("\n")[0].partition("/")
        if done.returncode != 0 or not top.isdigit() or not bottom.isdigit() or int(top) == 0 or int(bottom) == 0:
            return None
        return Fraction(int(top), int(bottom))

    def _run(self, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=self._creation_flags,
        )


def _tool(name: str) -> str:
    found: str | None = shutil.which(name)
    if found is None:
        raise DecodeError(f"{name} was not found on PATH")
    return found


def _fill(pipe: io.BufferedReader, target: memoryview) -> int:
    """Read until the frame is full or the pipe ends. One read may return less than a frame."""
    at: int = 0
    while at < len(target):
        got: int = pipe.readinto(target[at:])
        if got == 0:
            break
        at += got
    return at
