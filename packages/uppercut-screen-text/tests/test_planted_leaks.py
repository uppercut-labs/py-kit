"""Plant private text in a video and require the check to report its exact frames.

The first group uses a stand-in engine that "reads" a marker square, so which frames get read is tested exactly and
quickly. The second uses the real models.
"""
import shutil
import subprocess

import numpy as np
import pytest

from uppercut_screen_text import Reader, check, compile_patterns, cover_command, frames
from uppercut_screen_text.reader import Line

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
FPS = 30


def video(path, pictures, size):
    """Encode gray numpy frames."""
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s",
               f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-crf",
               "16", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, input=b"".join(p.tobytes() for p in pictures), check=True)
    return path


def marked(seconds, leak=(), cover=()):
    """A still page; frames in `leak` carry a white square, frames in `cover` are black."""
    out = []
    for n in range(round(seconds * FPS)):
        frame = np.full((180, 320), 60, np.uint8)
        if n in leak:
            frame[40:80, 40:80] = 255
        if n in cover:
            frame[:] = 0
        out.append(frame)
    return out


def marker(tile):
    return [Line("localhost:3000", (40, 40, 80, 80), 1.0)] if (tile[50:70, 50:70] > 200).all() else []


def run(path, windows=(), **more):
    return check(path, compile_patterns(), windows, reader=Reader(engine=marker), **more)


def test_three_frames_after_a_cover_are_reported_with_the_window_that_hides_them(tmp_path):
    path = video(tmp_path / "a.mp4", marked(3, leak=range(57, 60), cover=range(30, 57)), (320, 180))
    report = run(path, [(1.0, 1.9)])
    (leak,) = report.leaks
    assert (leak.first, leak.end, leak.frames) == (1.9, 2.0, 3)
    assert report.covers == [[1.4, 2.5]]
    assert not report.ok


def test_a_flash_between_two_samples_is_found(tmp_path):
    path = video(tmp_path / "b.mp4", marked(2, leak=range(31, 34)), (320, 180))
    (leak,) = run(path).leaks
    assert leak.frames == 3


def small_marker(tile):
    return [Line("localhost:3000", (40, 40, 46, 46), 1.0)] if (tile[41:45, 41:45] > 200).all() else []


def test_a_small_string_appearing_between_samples_is_walked_back_to_its_first_frame(tmp_path):
    """6 by 6 pixels on a 1280x720 page is too little to count as a sudden change: only the next sample sees it."""
    pictures = [np.full((720, 1280), 60, np.uint8) for _ in range(60)]
    for picture in pictures[31:]:  # the samples around it are frames 30 and 38
        picture[40:46, 40:46] = 255
    path = video(tmp_path / "s.mp4", pictures, (1280, 720))
    (leak,) = check(path, compile_patterns(), reader=Reader(engine=small_marker), edge=0).leaks
    assert (leak.first, leak.frames) == (round(31 / FPS, 3), 29)


def test_text_that_fades_in_is_not_hidden_by_an_earlier_reading(tmp_path):
    pictures = marked(6)
    for n, picture in enumerate(pictures):
        picture[40:80, 40:80] = min(255, 60 + n)  # one level a frame: no sudden change to notice
    path = video(tmp_path / "f.mp4", pictures, (320, 180))
    first = next(n for n, frame in enumerate(frames(path, 320, 180)) if marker(frame))
    (leak,) = run(path, edge=0).leaks
    assert abs(leak.first - first / FPS) <= 0.25  # within the few grey levels a reused reading spans
    assert leak.end == round(len(pictures) / FPS, 3)


def test_every_frame_at_a_window_edge_is_read_and_a_sample_elsewhere(tmp_path):
    path = video(tmp_path / "c.mp4", marked(3), (320, 180))
    assert run(path, [(1.0, 1.9)]).frames_read >= 64  # frames 12 to 75
    assert run(path).frames_read <= 14


def test_the_cover_command_removes_the_leak(tmp_path):
    path = video(tmp_path / "d.mp4", marked(2, leak=range(30, 36)), (320, 180))
    subprocess.run(cover_command(path, run(path).covers), check=True, capture_output=True)
    assert run(tmp_path / "d.covered.mp4").ok


def test_a_truncated_file_is_not_clean(tmp_path):
    path = video(tmp_path / "e.mp4", marked(2), (320, 180))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(path), "-c", "copy", "-movflags",
                    "+faststart", str(tmp_path / "fast.mp4")], check=True)
    data = (tmp_path / "fast.mp4").read_bytes()
    (tmp_path / "cut.mp4").write_bytes(data[: int(len(data) * 0.6)])
    try:
        assert not run(tmp_path / "cut.mp4").ok
    except ValueError:
        pass  # ffmpeg refused the file outright, which the command reports the same way


# the real models


def page(text, size, font_size, at, dark=False):
    from PIL import Image, ImageDraw, ImageFont

    paper, ink = (24, 224) if dark else (244, 16)
    image = Image.new("L", size, paper)
    ImageDraw.Draw(image).text(at, text, font=ImageFont.load_default(size=font_size), fill=ink)
    return np.array(image)


@pytest.fixture(scope="module")
def reader():
    pytest.importorskip("PIL")
    pytest.importorskip("rapidocr")
    return Reader()


@pytest.mark.parametrize("text", ["http://127.0.0.1:8080/app", "192.168.1.42", "buildbox.tail4f2a." + "ts" + ".net",
                                  "jane.doe@mail.example.org"])
def test_the_models_read_planted_private_text(tmp_path, reader, text):
    path = video(tmp_path / "a.mp4", [page(text, (640, 360), 30, (40, 150))] * 6, (640, 360))
    email = r"[\w.+-]+@(?!example\.com)[\w-]+\.\w+"
    assert check(path, compile_patterns([email]), reader=reader).leaks


def test_the_models_pass_public_text(tmp_path, reader):
    path = video(tmp_path / "a.mp4", [page("demo@example.com  8.8.8.8", (640, 360), 30, (40, 150))] * 6, (640, 360))
    assert check(path, compile_patterns([r"[\w.+-]+@(?!example\.com)[\w-]+\.\w+"]), reader=reader).ok


@pytest.mark.parametrize("dark", [True, False])
def test_one_small_line_on_an_empty_large_frame_is_read(tmp_path, reader, dark):
    """Read whole, the detector returns nothing here; the tiles are what finds it."""
    picture = page("open localhost:5173", (1920, 1080), 18, (1500, 900), dark=dark)
    path = video(tmp_path / "a.mp4", [picture] * 3, (1920, 1080))
    assert check(path, compile_patterns(), reader=reader).leaks
