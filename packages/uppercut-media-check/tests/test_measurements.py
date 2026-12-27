"""Black, still and silent stretches, the frame pace and the loudness, on clips where the truth is known."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from uppercut_media_check import Expected, Measured, Picture, Report, Sound, Span, check

from .clips import AAC, H264, SIZE, clip, ffmpeg

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)


def picture_of(report: Report) -> Picture:
    assert isinstance(report.measurement, Measured) and report.measurement.picture is not None
    return report.measurement.picture


def sound_of(report: Report) -> Sound:
    assert isinstance(report.measurement, Measured) and report.measurement.sound is not None
    return report.measurement.sound


def messages(report: Report) -> list[str]:
    return [f"{problem.check}: {problem.message}" for problem in report.problems]


@pytest.fixture
def parts(tmp_path: Path) -> Path:
    """1 s black, 2 s moving, 1.5 s still, 1 s moving, 0.5 s black; silent from 2 to 3.2 s."""
    black: str = f"color=black:s={SIZE}:r=30"
    moving: str = f"testsrc2=s={SIZE}:r=30"
    ffmpeg(
        "-f", "lavfi", "-i", f"{black}:d=1", "-f", "lavfi", "-i", f"{moving}:d=2",
        "-f", "lavfi", "-i", f"{moving},trim=end_frame=1,tpad=stop_mode=clone:stop=44",
        "-f", "lavfi", "-i", f"{moving}:d=1", "-f", "lavfi", "-i", f"{black}:d=0.5",
        "-f", "lavfi", "-i", "sine=440:r=48000:d=6,volume='if(between(t,2,3.2),0,1)':eval=frame",
        "-filter_complex", "[0][1][2][3][4]concat=n=5:v=1[v]", "-map", "[v]", "-map", "5:a", *H264, *AAC, tmp_path / "parts.mp4",
    )  # fmt: skip
    return tmp_path / "parts.mp4"


def test_the_stretches_are_where_they_were_put(parts: Path) -> None:
    report: Report = check(parts, Expected(most_still_seconds=1.2, most_silence_seconds=1, most_black_seconds=0.4))
    assert picture_of(report).frames == 180
    assert picture_of(report).black == (Span(0, 1), Span(5.5, 6))
    # Black does not move either: it is a still stretch of its own.
    # The moving part after the still one starts with the same picture, which makes that one a frame longer.
    first, middle, last = picture_of(report).still
    assert (first, last) == (Span(0, 1), Span(5.5, 6)) and middle == pytest.approx((3, 4.5 + 1 / 30))
    (silence,) = sound_of(report).silence
    assert silence == pytest.approx((2, 3.2), abs=0.05)
    assert [problem.check for problem in report.problems] == ["black", "black", "still", "silence"]
    assert "black: the picture is black from 0.00 to 1.00 s; the limit is 0.4 s" in messages(report)


def test_an_allowed_stretch_is_not_a_problem_and_one_beside_it_is(parts: Path) -> None:
    strict: Expected = Expected(most_black_seconds=0, most_still_seconds=None, most_silence_seconds=None)
    allowed: Expected = Expected(**{**vars(strict), "allow_black": (Span(0, 1), Span(5.5, float("inf")))})
    assert check(parts, allowed).passed
    only_start: Expected = Expected(**{**vars(strict), "allow_black": (Span(0, 1),)})
    assert messages(check(parts, only_start)) == ["black: the picture is black from 5.50 to 6.00 s; the limit is 0 s"]


def test_a_still_end_is_found(tmp_path: Path) -> None:
    frozen: str = f"testsrc2=s={SIZE}:r=30:d=1,tpad=stop_mode=clone:stop_duration=6"
    report: Report = check(clip(tmp_path / "a.mp4", picture=frozen, sound=None))
    assert messages(report) == ["still: the picture stands still from 0.97 to 7.00 s; the limit is 5 s"]


def test_a_small_moving_thing_is_not_a_still_picture(tmp_path: Path) -> None:
    dot: str = "color=gray:s=1280x720:r=30:d=6[b];color=white:s=16x16:r=30:d=6[d];[b][d]overlay=x='100+t*40':y=300"
    assert check(clip(tmp_path / "a.mp4", picture=dot, sound=None)).passed


def test_encoder_noise_on_a_frozen_picture_is_still(tmp_path: Path) -> None:
    grain: str = f"color=gray:s={SIZE}:r=30:d=6,noise=alls=3:allf=t"
    report: Report = check(clip(tmp_path / "a.mp4", picture=grain, sound=None))
    assert messages(report) == ["still: the picture stands still from start to end"]


def test_a_dark_page_with_a_little_text_is_not_black(tmp_path: Path) -> None:
    page: str = "color=black:s=640x360:r=30:d=2,drawbox=x=300:y=100:w=40:h=20:c=white:t=fill"
    report: Report = check(clip(tmp_path / "a.mp4", picture=page, sound=None), Expected(most_still_seconds=None))
    assert picture_of(report).black == () and report.passed


@pytest.mark.parametrize("pixels", ["yuv420p", "yuvj420p", "yuv422p10le"])
def test_black_is_black_in_every_range_and_depth(tmp_path: Path, pixels: str) -> None:
    source: str = f"color=black:s={SIZE}:r=30:d=1"
    ffmpeg("-f", "lavfi", "-i", source, "-c:v", "libx264", "-pix_fmt", pixels, tmp_path / "a.mp4")
    assert messages(check(tmp_path / "a.mp4")) == ["black: the picture is black from start to end"]


def test_a_short_file_that_is_all_silent_is_a_problem_below_the_limit(tmp_path: Path) -> None:
    report: Report = check(clip(tmp_path / "a.mp4", sound="anullsrc=r=48000:cl=stereo:d=4"), Expected(loudness_lufs=-14))
    assert messages(report) == ["silence: it is silent from start to end", "loudness: the sound is silent"]


def test_sound_that_ends_early(tmp_path: Path) -> None:
    report: Report = check(clip(tmp_path / "a.mp4", sound="sine=440:r=48000:d=3"))
    (message,) = messages(report)
    assert message in ("ends: the sound ends 0.99 s before the picture", "ends: the sound ends 1.00 s before the picture")
    assert check(tmp_path / "a.mp4", Expected(most_end_gap_seconds=None)).passed


def test_loudness_and_true_peak(tmp_path: Path) -> None:
    file: Path = clip(tmp_path / "a.mp4", sound="sine=1000:r=48000:d=4,volume=12dB")
    report: Report = check(file)
    integrated: float = sound_of(report).loudness.integrated
    peak: float = sound_of(report).loudness.true_peak
    assert -12 < integrated < -7 and -8 < peak < -4
    assert check(file, Expected(loudness_lufs=round(integrated), most_true_peak_dbtp=-1)).passed
    wrong: Report = check(file, Expected(loudness_lufs=-16, most_true_peak_dbtp=-20))
    assert [problem.check for problem in wrong.problems] == ["loudness", "true-peak"]


def test_a_varying_frame_rate(tmp_path: Path) -> None:
    whole: Path = clip(tmp_path / "a.mp4")
    ffmpeg("-i", whole, "-vf", "select='not(between(n,10,25))'", "-fps_mode", "vfr", *H264, tmp_path / "b.mp4")
    report: Report = check(tmp_path / "b.mp4")
    assert picture_of(report).frames == 104 and not picture_of(report).is_steady
    assert report.passed and any("frame rate varies" in warning for warning in report.warnings)
    assert picture_of(check(whole)).is_steady


@pytest.mark.parametrize("rate", ["24000/1001", "25", "60000/1001", "60"])
@pytest.mark.parametrize("container", ["mp4", "mkv"])
def test_constant_rates_are_steady_even_where_times_are_rounded(tmp_path: Path, rate: str, container: str) -> None:
    file: Path = clip(tmp_path / f"a.{container}", picture=f"testsrc2=s={SIZE}:r={rate}:d=4", sound=None)
    assert picture_of(check(file)).is_steady


def test_one_dropped_frame_near_the_end_is_not_steady(tmp_path: Path) -> None:
    ffmpeg("-i", clip(tmp_path / "a.mp4", sound=None), "-vf", "select='not(eq(n,117))'", "-fps_mode", "vfr", *H264, tmp_path / "b.mp4")
    assert not picture_of(check(tmp_path / "b.mp4")).is_steady


def test_cover_art_is_not_a_picture(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x64", "-frames:v", "1", tmp_path / "cover.png")
    ffmpeg(
        "-i", tmp_path / "cover.png", "-f", "lavfi", "-i", "sine=440:d=2", "-map", "1", "-map", "0",
        *AAC, "-c:v", "png", "-disposition:v", "attached_pic", tmp_path / "a.m4a",
    )  # fmt: skip
    report: Report = check(tmp_path / "a.m4a")
    assert report.media.video is None and report.passed, messages(report)
