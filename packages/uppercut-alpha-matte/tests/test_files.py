"""Files written with real ffmpeg, decoded again, and compared with the art."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from PIL import Image
from uppercut_alpha_matte import (
    AlphaFacts,
    AlphaFileError,
    AlphaWriter,
    Color,
    MatteError,
    Output,
    Picture,
    check_alpha,
    matte_videos,
    over,
)
from uppercut_alpha_matte.cli import main
from uppercut_rawvideo_decoder import RawVideoDecoder

from .art import BLACK, BLUE, HEIGHT, WHITE, WIDTH, ball, largest_difference, passes, store
from .fake import fake_ffmpeg

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

COUNT: Final[int] = 10
LIBVPX: Final[tuple[str, ...]] = ("-c:v", "libvpx-vp9")


@pytest.fixture
def art() -> list[Picture]:
    return [ball(30 + 4 * index) for index in range(COUNT)]


def read(path: Path) -> list[Picture]:
    """Straight RGBA frames, with the decoder that sees the transparency of VP9."""
    with RawVideoDecoder(path, pixel_format="rgba", input_args=LIBVPX if path.suffix == ".webm" else ()) as video:
        return [frame.astype(np.uint8) for frame in video]


def stream(path: Path, *names: str) -> list[str]:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", f"stream={','.join(names)}:stream_tags=alpha_mode", "-of", "default=nk=1:nw=1", str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.split()


@pytest.mark.parametrize(
    ("name", "codec", "pixels", "off"),
    [
        ("a.mov", "prores", ("yuva444p10le", "yuva444p12le"), 6),
        ("a.webm", "vp9", ("yuv420p", "yuva420p"), 30),
        ("a.mkv", "ffv1", ("bgra",), 2),
    ],
)
def test_two_passes_become_a_file_with_the_same_transparency(
    tmp_path: Path, art: list[Picture], name: str, codec: str, pixels: tuple[str, ...], off: int
) -> None:
    assert matte_videos(passes(tmp_path, art), [Output(tmp_path / name)]) == COUNT
    frames: list[Picture] = read(tmp_path / name)
    assert len(frames) == COUNT
    assert max(largest_difference(one, other) for one, other in zip(frames, art)) <= off
    alpha_off: list[int] = [int(np.abs(one[..., 3].astype(int) - other[..., 3]).max()) for one, other in zip(frames, art)]
    assert max(alpha_off) <= min(off, 14)
    facts: AlphaFacts = check_alpha(tmp_path / name)
    assert (facts.codec, facts.frames, facts.has_soft_edges) == (codec, COUNT, True) and facts.pixel_format in pixels
    assert facts.lowest <= 1 and facts.highest >= 254


@pytest.mark.parametrize("name", ["a.mov", "a.webm"])
def test_colors_are_stored_as_bt709_and_say_so(tmp_path: Path, name: str) -> None:
    flat: Picture = np.full((HEIGHT, WIDTH, 4), (30, 200, 60, 255), np.uint8)
    flat[:, :20, 3] = 0
    with AlphaWriter(Output(tmp_path / name), (WIDTH, HEIGHT), 25) as writer:
        for _ in range(3):
            writer.write(flat)
    assert stream(tmp_path / name, "color_space", "color_transfer", "color_primaries")[:3] == ["bt709"] * 3
    # Read with the matrix that an editor assumes for HD, whatever the file says.
    options: tuple[str, ...] = LIBVPX if name.endswith("webm") else ()
    with RawVideoDecoder(tmp_path / name, filters=["scale=in_color_matrix=bt709:in_range=tv,format=rgb24"], input_args=options) as video:
        assert np.allclose(next(video)[32, 60], (30, 200, 60), atol=4)


def test_scaling_does_not_pull_black_into_soft_edges(tmp_path: Path, art: list[Picture]) -> None:
    matte_videos(passes(tmp_path, art), [Output(tmp_path / "big.mkv", size=(WIDTH * 2, HEIGHT * 2))])
    frame: Picture = read(tmp_path / "big.mkv")[0]
    assert frame.shape == (HEIGHT * 2, WIDTH * 2, 4)
    soft: Picture = frame[(frame[..., 3] > 40) & (frame[..., 3] < 215)]
    assert len(soft) > 200
    # Every soft pixel still has the color of the art, not a darker one.
    assert np.abs(soft[:, :3].astype(int) - (230, 120, 40)).max() <= 8


def test_pixel_art_stays_in_whole_blocks(tmp_path: Path, art: list[Picture]) -> None:
    matte_videos(passes(tmp_path, art), [Output(tmp_path / "x4.mkv", size=(WIDTH * 4, HEIGHT * 4), scale_flags="neighbor")])
    frame: Picture = read(tmp_path / "x4.mkv")[0]
    small: Picture = frame[::4, ::4]
    assert np.array_equal(frame, small.repeat(4, axis=0).repeat(4, axis=1))
    assert largest_difference(small, art[0]) <= 2


def test_several_outputs_at_once_with_another_rate_and_a_preview(tmp_path: Path, art: list[Picture]) -> None:
    outputs: list[Output] = [
        Output(tmp_path / "plate.mov"),
        Output(tmp_path / "half.webm", fps=Fraction(25, 2)),
        Output(tmp_path / "stills" / "frame%05d.png"),
        Output(tmp_path / "preview.mp4"),
    ]
    assert matte_videos(passes(tmp_path, art), outputs) == COUNT
    assert len(read(tmp_path / "plate.mov")) == COUNT and len(read(tmp_path / "half.webm")) == COUNT // 2
    stills: list[Path] = sorted((tmp_path / "stills").iterdir())
    assert [still.name for still in stills] == [f"frame{number:05d}.png" for number in range(1, COUNT + 1)]
    with Image.open(stills[3]) as image:
        assert largest_difference(np.asarray(image), art[3]) <= 2
    preview: list[Picture] = read(tmp_path / "preview.mp4")
    assert len(preview) == COUNT
    # The half transparent side lies over a light square of 150: 0.5 * 230 + 0.5 * 150, and so on.
    x, y = 30 + 14, 26
    square: int = 150 if (x // 32 + y // 32) % 2 else 95
    assert np.allclose(preview[0][y, x, :3], [(channel + square) / 2 for channel in (230, 120, 40)], atol=8)
    with pytest.raises(AlphaFileError, match="old pictures would mix"):
        matte_videos(passes(tmp_path, art), [outputs[2]])


def test_passes_of_different_length_are_an_error_and_leave_nothing(tmp_path: Path, art: list[Picture]) -> None:
    black: Path = store(tmp_path / "black.mkv", [over(frame, BLACK) for frame in art])
    white: Path = store(tmp_path / "white.mkv", [over(frame, WHITE) for frame in art[:-3]])
    with pytest.raises(MatteError, match="one ends after 7 frames"):
        matte_videos([(black, BLACK), (white, WHITE)], [Output(tmp_path / "out" / "a.mov")])
    assert list((tmp_path / "out").iterdir()) == []


def test_passes_that_are_a_frame_apart_are_an_error(tmp_path: Path, art: list[Picture]) -> None:
    black: Path = store(tmp_path / "black.mkv", [over(frame, BLACK) for frame in art[1:]])
    white: Path = store(tmp_path / "white.mkv", [over(frame, WHITE) for frame in art[:-1]])
    with pytest.raises(MatteError, match="frame 0 does not fit together"):
        matte_videos([(black, BLACK), (white, WHITE)], [Output(tmp_path / "a.mov")])
    assert not (tmp_path / "a.mov").exists()


def test_leading_frames_can_be_left_out(tmp_path: Path, art: list[Picture]) -> None:
    lead: Picture = np.zeros((HEIGHT, WIDTH, 3), np.uint8)
    black: Path = store(tmp_path / "black.mkv", [lead, *(over(frame, BLACK) for frame in art)])
    white: Path = store(tmp_path / "white.mkv", [lead, *(over(frame, WHITE) for frame in art)])
    assert matte_videos([(black, BLACK), (white, WHITE)], [Output(tmp_path / "a.mkv")], skip_frames=1) == COUNT
    assert largest_difference(read(tmp_path / "a.mkv")[0], art[0]) <= 2


def test_a_damaged_pass_is_an_error(tmp_path: Path, art: list[Picture]) -> None:
    both: list[tuple[Path, Color]] = passes(tmp_path, art)
    data: bytes = both[1][0].read_bytes()
    both[1][0].write_bytes(data[: len(data) * 3 // 4])
    command: list[str] = ["video", f"#000000={both[0][0]}", f"#ffffff={both[1][0]}", "--out", str(tmp_path / "a.mov")]
    assert main(command) == 1
    assert not (tmp_path / "a.mov").exists() and not (tmp_path / "a.partial.mov").exists()


def test_a_render_is_never_written_over(tmp_path: Path, art: list[Picture], capsys: pytest.CaptureFixture[str]) -> None:
    renders: list[tuple[Path, Color]] = passes(tmp_path, art)
    command: list[str] = ["video", f"#000000={renders[0][0]}", f"#ffffff={renders[1][0]}"]
    (tmp_path / "same.mkv").hardlink_to(renders[1][0])  # As PASS-1.MKV is, on a disk that ignores case.
    picture: Path = tmp_path / "green.png"
    Image.fromarray(over(art[4], (0, 200, 40))).save(picture)
    before: dict[str, bytes] = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    for arguments in (
        [*command, "--out", str(renders[0][0])],
        [*command, "--out", str(tmp_path / "a.mov"), "--out", str(tmp_path / "same.mkv")],
        [*command, "--out", str(tmp_path / "a.mov"), "--out", str(tmp_path / "a.mov")],
        ["key", str(picture), "--out", str(picture)],
        ["image", "--on", str(picture), "--on", str(picture), "--out", str(picture)],
    ):
        assert main(arguments) == 1
        assert "nothing was written" in capsys.readouterr().err
        assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_a_picture_that_cannot_keep_transparency_is_not_written(tmp_path: Path) -> None:
    (tmp_path / "old.jpg").write_bytes(b"old")
    Image.fromarray(over(ball(), (0, 200, 40))).save(tmp_path / "green.png")
    with pytest.raises(SystemExit) as stopped:
        main(["key", str(tmp_path / "green.png"), "--out", str(tmp_path / "old.jpg")])
    assert stopped.value.code == 2 and (tmp_path / "old.jpg").read_bytes() == b"old"


@pytest.mark.parametrize("limit", ["nan", "inf"])
def test_a_limit_that_is_no_limit_is_a_wrong_command(tmp_path: Path, limit: str) -> None:
    """Nothing is ever more than nan, so passes that do not belong together would make a matte."""
    Image.fromarray(over(ball(30), BLACK)).save(tmp_path / "black.png")
    Image.fromarray(over(ball(60), BLUE)).save(tmp_path / "moved.png")
    pictures: list[str] = ["--on", str(tmp_path / "black.png"), "--on", str(tmp_path / "moved.png")]
    with pytest.raises(SystemExit) as stopped:
        main(["image", *pictures, "--out", str(tmp_path / "x.png"), "--max-error", limit])
    assert stopped.value.code == 2 and not (tmp_path / "x.png").exists()


def test_an_encoder_that_fails_is_an_error_and_an_old_file_stays(tmp_path: Path, art: list[Picture]) -> None:
    (tmp_path / "a.mp4").write_bytes(b"old")
    odd: Output = Output(tmp_path / "a.mp4", size=(95, 63))  # H.264 in 4:2:0 needs even sides.
    with pytest.raises(AlphaFileError, match="not divisible by 2"):
        matte_videos(passes(tmp_path, art), [odd])
    assert (tmp_path / "a.mp4").read_bytes() == b"old" and not (tmp_path / "a.partial.mp4").exists()


def test_an_encoder_that_fails_at_the_very_end_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ffmpeg(
        tmp_path / "bin", "sys.stdin.buffer.read(); sys.stderr.write('no room for the index\\n'); sys.exit(3)", monkeypatch
    )
    with (
        pytest.raises(AlphaFileError, match="exit code 3 after 1 frames\nno room for the index"),
        AlphaWriter(Output(tmp_path / "a.mov"), (WIDTH, HEIGHT), 25) as writer,
    ):
        writer.write(ball())


def test_a_writer_that_got_no_frames_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(AlphaFileError), AlphaWriter(Output(tmp_path / "a.mkv"), (8, 8), 25):
        pass
    with pytest.raises(ValueError, match="8 x 8 x 4"), AlphaWriter(Output(tmp_path / "a.mkv"), (8, 8), 25) as writer:
        writer.write(ball())
    assert list(tmp_path.iterdir()) == []


def test_the_check_sees_a_file_that_lost_its_transparency(tmp_path: Path, art: list[Picture]) -> None:
    matte_videos(passes(tmp_path, art), [Output(tmp_path / "a.webm"), Output(tmp_path / "a.mov")])
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(tmp_path / "a.webm"), "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", str(tmp_path / "b.webm")],
        check=True,
    )  # fmt: skip
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(tmp_path / "a.mov"), "-c:v", "prores_ks", "-profile:v", "hq", str(tmp_path / "b.mov")],
        check=True,
    )  # fmt: skip
    for name in ("b.webm", "b.mov"):
        with pytest.raises(AlphaFileError, match="has no transparency"):
            check_alpha(tmp_path / name)
    assert main(["check", str(tmp_path / "a.webm"), str(tmp_path / "a.mov")]) == 0
    assert main(["check", str(tmp_path / "a.webm"), str(tmp_path / "b.mov")]) == 1


def test_a_file_that_shows_nothing_at_all_fails_the_check(tmp_path: Path) -> None:
    with AlphaWriter(Output(tmp_path / "a.mkv"), (WIDTH, HEIGHT), 25) as writer:
        writer.write(np.zeros((HEIGHT, WIDTH, 4), np.uint8))
    with pytest.raises(AlphaFileError, match="transparent everywhere"):
        check_alpha(tmp_path / "a.mkv")


def test_the_picture_commands(tmp_path: Path, art: list[Picture], capsys: pytest.CaptureFixture[str]) -> None:
    for name, background in (("black", BLACK), ("blue", BLUE), ("green", (0, 200, 40))):
        Image.fromarray(over(art[4], background)).save(tmp_path / f"{name}.png")
    out: Path = tmp_path / "logo.png"
    assert main(["image", "--on", str(tmp_path / "black.png"), "--on", str(tmp_path / "blue.png"), "--out", str(out)]) == 0
    assert "opaque" in capsys.readouterr().out
    with Image.open(out) as image:
        assert largest_difference(np.asarray(image), art[4]) <= 3
    assert main(["key", str(tmp_path / "green.png"), "--out", str(tmp_path / "keyed.png")]) == 0
    with Image.open(tmp_path / "keyed.png") as image:
        assert image.mode == "RGBA" and np.asarray(image)[0, 0, 3] == 0
    Image.fromarray(over(art[6], BLUE)).save(tmp_path / "moved.png")
    assert main(["image", "--on", str(tmp_path / "black.png"), "--on", str(tmp_path / "moved.png"), "--out", str(tmp_path / "x.png")]) == 1
    assert main(["image", "--on", str(out), "--on", str(tmp_path / "blue.png"), "--out", str(tmp_path / "x.png")]) == 1
    assert "has transparency already" in capsys.readouterr().err and not (tmp_path / "x.png").exists()


def test_a_name_that_the_terminal_cannot_show(tmp_path: Path, art: list[Picture]) -> None:
    file: Path = tmp_path / "\u590f.mkv"
    with AlphaWriter(Output(file), (WIDTH, HEIGHT), 24) as writer:
        writer.write(art[0])
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_alpha_matte", "check", str(file)],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "\\u590f.mkv" in done.stdout
