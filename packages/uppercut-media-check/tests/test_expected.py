"""The facts of a file against what was asked for, through the command."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from uppercut_media_check import Span
from uppercut_media_check.cli import main, parse_rate, parse_size, parse_spans, read_limit

from .clips import clip, ffmpeg

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

RIGHT: Final[tuple[str, ...]] = (
    "--size", "320x180", "--fps", "30", "--frames", "120", "--duration", "4", "--video-codec", "h264", "--pix-fmt", "yuv420p",
    "--color", "bt709", "--audio", "required", "--audio-codec", "aac", "--sample-rate", "48000", "--channels", "1", "--faststart",
)  # fmt: skip


@pytest.fixture
def good(tmp_path: Path) -> Path:
    return clip(tmp_path / "good.mp4", "-movflags", "+faststart")


def test_a_file_that_is_what_was_asked_for(good: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(good), *RIGHT]) == 0
    assert "h264 320x180 30 fps yuv420p; aac 48000 Hz 1 ch; 120 frames, 4.00 s" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("option", "value", "said"),
    [
        ("--size", "1920x1080", "size: the size is 320x180, not 1920x1080"),
        ("--fps", "29.97", "frame-rate: the frame rate is 30.000, not 29.970"),
        ("--frames", "121", "frames: it has 120 frames, not 121"),
        ("--duration", "4.2", "duration: it lasts 4.000 s, not 4.200 s"),
        ("--video-codec", "hevc", "video-codec: the video codec is h264, not hevc"),
        ("--pix-fmt", "yuv444p", "pixel-format: the pixel format is yuv420p, not yuv444p"),
        ("--color", "bt2020", "color: the color matrix tag is bt709, not bt2020"),
        ("--audio", "none", "audio: there is a sound stream, and there should be none"),
        ("--audio-codec", "opus", "audio-codec: the audio codec is aac, not opus"),
        ("--sample-rate", "44100", "sample-rate: the sample rate is 48000, not 44100"),
        ("--channels", "2", "channels: the number of channels is 1, not 2"),
    ],
)
def test_each_fact_that_differs_is_named(good: Path, capsys: pytest.CaptureFixture[str], option: str, value: str, said: str) -> None:
    assert main([str(good), option, value]) == 1
    assert said in capsys.readouterr().out


def test_untagged_color_is_a_warning_until_it_is_asked_for(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", tmp_path / "a.mp4")
    assert main([str(tmp_path / "a.mp4")]) == 0
    assert "warning  color tags are missing" in capsys.readouterr().out
    assert main([str(tmp_path / "a.mp4"), "--color", "bt709"]) == 1
    assert "color: the color primaries tag is not given, not bt709" in capsys.readouterr().out


def test_an_index_at_the_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(clip(tmp_path / "a.mp4")), "--faststart"]) == 1
    assert "faststart: the index is not at the front" in capsys.readouterr().out


def test_a_turned_picture_is_measured_as_it_is_shown(good: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ffmpeg("-display_rotation", "90", "-i", good, "-c", "copy", tmp_path / "phone.mp4")
    assert main([str(tmp_path / "phone.mp4"), "--size", "180x320"]) == 0
    assert "stored turned by 90 degrees" in capsys.readouterr().out


def test_no_sound_and_no_picture_when_they_were_asked_for(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mute: Path = clip(tmp_path / "a.mp4", sound=None)
    assert main([str(mute)]) == 0
    assert main([str(mute), "--audio", "required"]) == 1
    assert main([str(mute), "--loudness", "-14"]) == 1
    ffmpeg("-f", "lavfi", "-i", "sine=440:d=2", tmp_path / "a.wav")
    assert main([str(tmp_path / "a.wav")]) == 0
    capsys.readouterr()
    assert main([str(tmp_path / "a.wav"), "--frames", "60"]) == 1
    assert "picture: there is no picture" in capsys.readouterr().out


def test_one_bad_file_among_good_ones_decides_the_exit_code(good: Path, tmp_path: Path) -> None:
    assert main([str(good), str(good)]) == 0
    assert main([str(good), str(tmp_path / "gone.mp4"), str(good)]) == 2
    assert main([str(tmp_path / "gone.mp4"), str(good), "--frames", "1"]) == 2


def test_the_json_holds_everything_and_leaves_no_file_out(good: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    silent: Path = clip(tmp_path / "silent.mp4", sound="anullsrc=d=4")
    assert main([str(good), str(silent), str(tmp_path / "gone.mp4"), "--json", "-"]) == 2
    records: list[dict[str, object]] = json.loads(capsys.readouterr().out)
    assert [record["passed"] for record in records] == [True, False, False]
    assert records[0]["media"] | {"path": ""} == {  # type: ignore[operator]  # a decoded JSON object
        "path": "", "size_bytes": good.stat().st_size, "container": "mov,mp4,m4a,3gp,3g2,mj2", "duration_seconds": 4.0,
        "video": {
            "index": 0, "codec": "h264", "width": 320, "height": 180, "rotation": 0, "pixel_format": "yuv420p",
            "frame_rate": "30", "color": {"primaries": "bt709", "transfer": "bt709", "matrix": "bt709"},
        },
        "audio": {"index": 1, "codec": "aac", "sample_rate": 48000, "channels": 1}, "audio_streams": 1, "is_faststart": True,
    }  # fmt: skip
    assert records[1]["measurement"]["sound"]["loudness"] == {"integrated": None, "true_peak": None, "lra": None}  # type: ignore[index]  # a decoded JSON object
    assert "is not a file" in str(records[2]["not_measured"])


def test_the_json_never_goes_over_a_film(good: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """As with `media-check --json *.mp4`, where the first film takes the place of the file name."""
    before: bytes = good.read_bytes()
    with pytest.raises(SystemExit) as stopped:
        main(["--json", str(good), str(good)])
    assert stopped.value.code == 2 and good.read_bytes() == before
    capsys.readouterr()
    assert main([str(good), "--json", str(tmp_path / "nowhere" / "a.json")]) == 2
    assert "not written" in capsys.readouterr().err


@pytest.mark.parametrize("option", ["--duration", "--tolerance", "--loudness", "--loudness-tolerance", "--true-peak"])
def test_a_value_that_is_not_a_number_never_passes(good: Path, option: str) -> None:
    others: dict[str, list[str]] = {"--tolerance": ["--duration", "4"], "--loudness-tolerance": ["--loudness", "-21"]}
    assert main([str(good), *others.get(option, []), option, "nan"]) == 1


def test_names_that_look_like_options_or_addresses(good: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("take 1:2 'final'.mp4", "concat:x.mp4"):
        Path(name).write_bytes(good.read_bytes())
        assert main([name]) == 0


def test_reading_of_option_values() -> None:
    assert parse_rate("59.94") == Fraction(60000, 1001) == parse_rate("60000/1001")
    assert parse_rate("23.976") == parse_rate("23.98") == Fraction(24000, 1001)
    assert [parse_rate(text) for text in ("24", "30", "60", "12.5")] == [24, 30, 60, Fraction(25, 2)]
    assert parse_size("1080x1920") == (1080, 1920)
    assert read_limit("off") is None and read_limit("0") == 0
    assert parse_spans(":1.5,28:") == (Span(0, 1.5), Span(28, float("inf")))
    for reader, text in ((parse_rate, "0"), (parse_rate, "1/0"), (parse_size, "1080"), (read_limit, "-1"), (read_limit, "nan"),
                         (parse_spans, "3:1"), (parse_spans, "3"), (parse_spans, "a:b")):  # fmt: skip
        with pytest.raises(argparse.ArgumentTypeError):
            reader(text)


def test_a_silence_limit_below_what_is_measured_is_refused(good: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        main([str(good), "--max-silence", "0.05"])
    assert stopped.value.code == 2


def test_a_name_that_the_terminal_cannot_show(good: Path, tmp_path: Path) -> None:
    file: Path = tmp_path / "\u590f.mp4"
    good.rename(file)
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_media_check", str(file)],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "\\u590f.mp4" in done.stdout
