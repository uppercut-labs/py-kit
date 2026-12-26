import json
import shutil
import subprocess

import pytest
from PIL import Image

from uppercut_contact_sheet import Level, Word, draw_strip, probe_fps, sound_levels, stack, strip_times, video_strip
from uppercut_contact_sheet.cli import main

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
TOP, BOTTOM = 26 + 107, 26 + 107 + 160  # 190 px wide 16:9 frames under a 26 px title


def x_of(t, at=2.0, span=1.5, width=1920):
    return int((t - at + span) / (2 * span) * width) + 2


@pytest.fixture
def clip(tmp_path):
    """Red until 2 s, then blue; a tone until 1.9 s and a loud 20 ms burst at 3.1 s."""
    path = tmp_path / "clip.mp4"
    tone = "aevalsrc='if(lt(t,1.9),0.2*sin(2*PI*200*t),if(between(t,3.1,3.12),0.9*sin(2*PI*1500*t),0))':s=48000:d=4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x180:r=30:d=2[a];color=blue:s=320x180:r=30:d=2[b];[a][b]concat=n=2",
                    "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


@needs_ffmpeg
def test_strip_shows_the_cut_the_burst_and_the_word(clip):
    image = video_strip(clip, 2.0, [Word(1.5, 1.95, "imagin")], voiced=lambda t: t < 1.9)
    assert image.size == (1920, BOTTOM + 58)
    assert image.getpixel((4 * 192 + 150, 60))[0] > 150  # the last frame before the cut
    assert image.getpixel((5 * 192 + 40, 60))[2] > 150  # the first frame after it
    r, g, b = image.getpixel((x_of(1.2), BOTTOM - 20))
    assert g > r + 60  # voiced
    r, g, b = image.getpixel((x_of(3.105), TOP + 40))
    assert r == g == b > 100  # the burst reaches above -20 dB, and is not a voice
    assert max(image.getpixel((x_of(3.3), BOTTOM - 20))) < 60  # silence
    box = image.crop((x_of(1.5), BOTTOM + 6, x_of(1.9), BOTTOM + 28))
    assert box.getpixel((box.width - 4, 10)) == (30, 45, 80)
    assert box.convert("L").getextrema()[1] > 200  # the word is written in it


@needs_ffmpeg
def test_sound_levels_measure_the_right_seconds(clip):
    levels = sound_levels(clip, 1.0, 3.5)
    at = {round(x.at, 3): x.db for x in levels}
    assert at[1.5] == pytest.approx(-17, abs=1.5)
    assert at[2.5] < -55
    assert max(levels, key=lambda x: x.db).at == pytest.approx(3.11, abs=0.02)
    assert sound_levels(clip, -2, -1) == []


@needs_ffmpeg
def test_a_silent_video_still_gets_a_strip(tmp_path):
    path = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=25:d=1", "-pix_fmt", "yuv420p", str(path)], check=True)
    assert probe_fps(path) == 25
    assert video_strip(path, 0.5).width == 1920


@needs_ffmpeg
def test_cli_around(clip, tmp_path, capsys):
    words = tmp_path / "words.json"
    words.write_text(json.dumps({"segments": [{"words": [[1.5, 1.9, " cut", 0.9], {"start": 2.1, "end": 2.4, "word": " off"}]}]}), encoding="utf-8")
    out = tmp_path / "strips.jpg"
    assert main(["--video", str(clip), "--around", "2,0:03", "--words", str(words), "-o", str(out)]) == 0
    assert capsys.readouterr().out.strip() == str(out)
    with Image.open(out) as image:
        assert image.size == (1920, 2 * (BOTTOM + 58 + 8))


def test_strip_times_put_the_middle_frames_on_either_side():
    times = strip_times(10.0, 30)
    assert len(times) == 10
    assert times[4] < 10.0 - 1 / 30 < times[5] < 10.0  # a seek returns the next frame from each
    assert times[5] - times[4] == pytest.approx(1 / 30)
    assert times[0] == pytest.approx(8.65)


def test_draw_strip_checks_its_arguments():
    with pytest.raises(ValueError):
        draw_strip([], [], [], at=1)
    with pytest.raises(ValueError):
        draw_strip([Image.new("RGB", (16, 9))], [Level(1, -10)], [], at=1, span=0)
    with pytest.raises(ValueError):
        stack([])
