"""Real clips through real ffmpeg, compared with the pixels that went in."""

from __future__ import annotations

import os
import shutil
import subprocess
from fractions import Fraction
from itertools import islice
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from numpy.typing import NDArray
from uppercut_rawvideo_decoder import DecodeError, Frame, PixelFormat, RawVideoDecoder
from uppercut_rawvideo_encoder import RawVideoEncoder

from .fake import fake_ffmpeg

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

WIDTH: Final[int] = 64
HEIGHT: Final[int] = 48
COUNT: Final[int] = 40


def numbered(index: int) -> NDArray[np.uint8]:
    """A frame that says which one it is: its brightness is the index, and its corner is red."""
    frame: NDArray[np.uint8] = np.full((HEIGHT, WIDTH, 3), 40 + index * 4, np.uint8)
    frame[:8, :8] = (255, 0, 0)
    return frame


def index_of(frame: Frame) -> int:
    """The index that `numbered` put in."""
    return round((float(frame[24:, 32:].mean()) - 40) / 4)


def ffmpeg(*arguments: str | Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, arguments)], check=True)


@pytest.fixture
def lossless(tmp_path: Path) -> Path:
    """40 numbered frames at 25 a second, stored without loss."""
    raw: bytes = b"".join(numbered(index).tobytes() for index in range(COUNT))
    source: list[str] = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}", "-r", "25", "-i", "-"]
    subprocess.run(["ffmpeg", "-v", "error", *source, "-c:v", "ffv1", str(tmp_path / "a.mkv")], input=raw, check=True)
    return tmp_path / "a.mkv"


@pytest.fixture
def movie(tmp_path: Path) -> Path:
    """120 H.264 frames with the index at the front, and a sound."""
    ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", "-f", "lavfi", "-i", "sine=440:d=4", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", tmp_path / "movie.mp4",
    )  # fmt: skip
    return tmp_path / "movie.mp4"


def test_every_frame_comes_out_once_in_order_with_its_pixels(lossless: Path) -> None:
    with RawVideoDecoder(lossless) as video:
        assert video.size == (WIDTH, HEIGHT) and video.frame_rate == 25
        for index, frame in enumerate(video):
            assert np.array_equal(frame, numbered(index))
        assert video.frames == COUNT


def test_frames_are_separate_and_can_be_changed(lossless: Path) -> None:
    with RawVideoDecoder(lossless) as video:
        frames: list[Frame] = list(video)
    frames[0][:] = 0
    assert np.array_equal(frames[1], numbered(1))


@pytest.mark.parametrize(
    ("pixel_format", "shape", "red"),
    [
        ("gray", (48, 64), None),
        ("gray16le", (48, 64), None),
        ("bgr24", (48, 64, 3), [0, 0, 255]),
        ("rgb48le", (48, 64, 3), [65535, 0, 0]),
        ("rgba", (48, 64, 4), [255, 0, 0, 255]),
        ("bgra", (48, 64, 4), [0, 0, 255, 255]),
        ("rgba64le", (48, 64, 4), [65535, 0, 0, 65535]),
        ("yuv444p", (3, 48, 64), None),
    ],
)
def test_pixel_formats(lossless: Path, pixel_format: PixelFormat, shape: tuple[int, ...], red: list[int] | None) -> None:
    with RawVideoDecoder(lossless, pixel_format=pixel_format, count=2) as video:
        frame: Frame = next(video)
    assert frame.shape == shape
    assert frame.dtype == (np.uint16 if pixel_format.endswith("le") else np.uint8)
    if red is not None:
        # ffmpeg's way from 8 to 16 bits is a step or two off at the ends.
        assert np.allclose(frame[2, 2], red, atol=0 if frame.dtype == np.uint8 else 300)
    if pixel_format == "yuv444p":
        # Studio range red in BT.601, plane by plane.
        assert np.allclose(frame[:, 2, 2], [81, 90, 240], atol=2)


def test_start_and_count_give_exactly_those_frames(lossless: Path) -> None:
    with RawVideoDecoder(lossless, start_frame=7, count=5) as video:
        assert [index_of(frame) for frame in video] == [7, 8, 9, 10, 11]
    with RawVideoDecoder(lossless, start_seconds=0.8, count=3) as video:
        assert [index_of(frame) for frame in video] == [20, 21, 22]


def test_a_count_that_the_file_does_not_have_is_an_error(lossless: Path) -> None:
    with RawVideoDecoder(lossless, count=COUNT) as video:
        assert sum(1 for _ in video) == COUNT
    with pytest.raises(DecodeError, match="only 40 of the 41 frames") as caught, RawVideoDecoder(lossless, count=41) as video:
        list(video)
    assert caught.value.frames == COUNT
    with pytest.raises(DecodeError, match="no frames there"), RawVideoDecoder(lossless, start_frame=40) as video:
        list(video)


def test_fps_repeats_and_drops_frames(lossless: Path) -> None:
    with RawVideoDecoder(lossless, fps=50) as video:
        assert video.frame_rate == 50
        assert [index_of(frame) for frame in islice(video, 6)] == [0, 0, 1, 1, 2, 2]
    with RawVideoDecoder(lossless, fps=Fraction(25, 2)) as video:
        assert sum(1 for _ in video) == COUNT // 2


def test_filters_decide_the_size_and_size_scales_after_them(lossless: Path) -> None:
    with RawVideoDecoder(lossless, filters=["crop=8:8:0:0"], count=1) as video:
        assert video.size == (8, 8)
        assert (next(video) == (255, 0, 0)).all()
    with RawVideoDecoder(lossless, filters=["crop=8:8:0:0"], size=(20, 10), scale_flags="neighbor", count=1) as video:
        assert next(video).shape == (10, 20, 3)


def test_a_turned_picture_comes_out_as_it_is_shown(movie: Path, tmp_path: Path) -> None:
    ffmpeg("-display_rotation", "90", "-i", movie, "-c", "copy", tmp_path / "phone.mp4")
    with RawVideoDecoder(movie, count=1) as video:
        upright: Frame = next(video)
    with RawVideoDecoder(tmp_path / "phone.mp4", count=1) as video:
        assert video.size == (180, 320)
        # Turning first and converting the color after it rounds a little differently in newer versions of ffmpeg.
        assert np.abs(next(video).astype(np.int16) - np.rot90(upright)).mean() < 2


def test_a_varying_frame_rate_gives_the_stored_frames_and_nothing_more(lossless: Path, tmp_path: Path) -> None:
    ffmpeg("-i", lossless, "-vf", "select='not(between(n,10,19))'", "-fps_mode", "vfr", "-c:v", "ffv1", tmp_path / "vfr.mkv")
    kept: list[int] = [*range(10), *range(20, COUNT)]
    with RawVideoDecoder(tmp_path / "vfr.mkv") as video:
        assert [index_of(frame) for frame in video] == kept
    with RawVideoDecoder(tmp_path / "vfr.mkv", fps=25) as video:
        assert [index_of(frame) for frame in video] == [*range(10), *[9] * 10, *range(20, COUNT)]


def test_a_stream_that_changes_its_size_still_gives_frames_of_one_size(tmp_path: Path) -> None:
    for name, size in (("a", "320x180"), ("b", "160x90")):
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=1", "-c:v", "mpeg2video", tmp_path / f"{name}.m2v")
    (tmp_path / "joined.m2v").write_bytes((tmp_path / "a.m2v").read_bytes() + (tmp_path / "b.m2v").read_bytes())
    with RawVideoDecoder(tmp_path / "joined.m2v") as video:
        shapes: set[tuple[int, ...]] = {frame.shape for frame in video}
        assert video.frames in (59, 60)  # ffmpeg may drop the last one before the change
    assert shapes == {(180, 320, 3)}


@pytest.mark.parametrize("name", ["movie.mp4", "movie.webm"])
def test_a_file_cut_in_half_is_an_error_at_the_place_where_it_ends(movie: Path, tmp_path: Path, name: str) -> None:
    if name == "movie.webm":
        ffmpeg("-i", movie, "-c:v", "libvpx-vp9", "-deadline", "realtime", "-c:a", "libopus", tmp_path / name)
    data: bytes = (tmp_path / name).read_bytes()
    (tmp_path / name).write_bytes(data[: len(data) // 2])
    seen: int = 0
    with pytest.raises(DecodeError, match="damaged or cut off") as caught, RawVideoDecoder(tmp_path / name) as video:
        for _ in video:
            seen += 1
    assert 30 < seen < 90 and caught.value.frames == seen


def test_damage_in_the_middle_is_an_error(movie: Path) -> None:
    packets: str = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size", "-of", "csv=p=0", str(movie)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    # Inside a packet of the picture: this package does not read the sound beside it.
    size, start = (int(value) for value in packets.splitlines()[60].split(",")[:2])
    data: bytearray = bytearray(movie.read_bytes())
    data[start : start + size] = bytes(value ^ 0x5A for value in data[start : start + size])
    movie.write_bytes(data)
    with pytest.raises(DecodeError, match="damaged"), RawVideoDecoder(movie) as video:
        list(video)


def ffmpeg_of(video: RawVideoDecoder) -> subprocess.Popen[bytes]:
    """The process behind it."""
    process: subprocess.Popen[bytes] | None = video._process
    assert process is not None
    return process


def test_leaving_early_stops_ffmpeg_and_is_no_error(movie: Path) -> None:
    with RawVideoDecoder(movie) as video:
        next(video)
        process: subprocess.Popen[bytes] = ffmpeg_of(video)
        assert process.poll() is None
    assert process.poll() is not None
    with pytest.raises(RuntimeError, match="inside a with block"):
        next(video)


def test_an_exception_in_the_loop_comes_through_and_stops_ffmpeg(movie: Path) -> None:
    with pytest.raises(KeyError), RawVideoDecoder(movie, count=1) as video:
        for _ in video:
            raise KeyError("mine")
    assert ffmpeg_of(video).poll() is not None


def test_the_last_frame_is_checked_also_without_asking_for_one_more(movie: Path) -> None:
    data: bytes = movie.read_bytes()
    movie.write_bytes(data[: len(data) // 2])
    with pytest.raises(DecodeError), RawVideoDecoder(movie, count=120) as video:
        for _ in range(120):
            next(video)


def test_a_flood_of_messages_does_not_block_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ffmpeg(
        tmp_path / "bin",
        "sys.stderr.write('x' * 3_000_000); sys.stderr.flush(); sys.stdout.buffer.write(bytes(12)); sys.stdout.flush(); sys.exit(1)",
        monkeypatch,
    )
    (tmp_path / "a.mp4").write_bytes(b"x")
    with pytest.raises(DecodeError, match="exit code 1") as caught, RawVideoDecoder(tmp_path / "a.mp4", size=(2, 2)) as video:
        assert next(video).tolist() == [[[0, 0, 0]] * 2] * 2
        next(video)
    assert len(str(caught.value)) < 5000


def test_a_frame_that_ends_half_way_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ffmpeg(tmp_path / "bin", "sys.stdout.buffer.write(bytes(20))", monkeypatch)
    (tmp_path / "a.mp4").write_bytes(b"x")
    with pytest.raises(DecodeError, match="ends inside frame 1"), RawVideoDecoder(tmp_path / "a.mp4", size=(2, 2)) as video:
        list(video)


def test_files_that_cannot_be_read(tmp_path: Path) -> None:
    with pytest.raises(DecodeError, match="not a file"):
        RawVideoDecoder(tmp_path / "gone.mp4")
    (tmp_path / "a.mp4").write_text("no video", encoding="utf-8")
    with pytest.raises(DecodeError, match="no frame could be read"):
        RawVideoDecoder(tmp_path / "a.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=440:d=1", tmp_path / "a.wav")
    with pytest.raises(DecodeError, match="no frame could be read"):
        RawVideoDecoder(tmp_path / "a.wav")


def test_wrong_arguments(lossless: Path) -> None:
    with pytest.raises(ValueError, match="not both"):
        RawVideoDecoder(lossless, start_frame=1, start_seconds=1)
    with pytest.raises(ValueError, match="count"):
        RawVideoDecoder(lossless, count=0)
    with pytest.raises(ValueError, match="start"):
        RawVideoDecoder(lossless, start_frame=-1)
    with pytest.raises(RuntimeError, match="inside a with block"):
        next(RawVideoDecoder(lossless))
    with RawVideoDecoder(lossless, count=1) as video:
        list(video)
    with pytest.raises(RuntimeError, match="once"), video:
        pass


@pytest.mark.skipif(os.name == "nt", reason="Windows allows no colon in a name")
def test_names_with_a_colon(lossless: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    lossless.rename(tmp_path / "take 1:2.mkv")
    with RawVideoDecoder("take 1:2.mkv") as video:
        assert video.frame_rate == 25 and sum(1 for _ in video) == COUNT


def test_changing_a_video_and_keeping_its_sound(movie: Path, tmp_path: Path) -> None:
    """The example in the README."""
    out: Path = tmp_path / "inverted.mp4"
    with RawVideoDecoder(movie) as video:
        assert video.frame_rate is not None
        with RawVideoEncoder(
            out, video.size, video.frame_rate, crf=16, preset="ultrafast",
            extra_inputs=["-i", str(movie)], output_args=["-map", "0:v", "-map", "1:a?", "-c:a", "copy"],
        ) as encoder:  # fmt: skip
            for frame in video:
                encoder.write(255 - frame)
    with RawVideoDecoder(movie) as before, RawVideoDecoder(out) as after:
        differences: list[float] = [float(np.abs(255 - one.astype(np.int16) - two).mean()) for one, two in zip(before, after, strict=True)]
    assert len(differences) == 120 and max(differences) < 6
    streams: str = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert streams.split() == ["h264", "aac"]
