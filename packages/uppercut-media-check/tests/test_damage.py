"""Files that are cut off or damaged, which ffmpeg by itself lets through."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from uppercut_media_check import Damaged, Measured, Measurement, MediaError, Report, check, probe
from uppercut_media_check.cli import main
from uppercut_media_check.measure import _errors

from .clips import WEBM, clip, cut, ffmpeg, plain_decode_exit
from .fake import fake_ffmpeg

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)


def checks(report: Report) -> set[str]:
    return {problem.check for problem in report.problems}


def test_a_whole_file_passes(tmp_path: Path) -> None:
    report: Report = check(clip(tmp_path / "a.mp4"))
    assert report.passed
    assert isinstance(report.measurement, Measured)
    assert report.measurement.picture is not None and report.measurement.picture.frames == 120
    assert report.warnings == ()


def test_a_file_cut_in_half_fails_although_ffmpeg_exits_0_and_the_file_says_it_is_whole(tmp_path: Path) -> None:
    half: Path = cut(clip(tmp_path / "a.mp4", "-movflags", "+faststart"), 0.5)
    assert plain_decode_exit(half) == 0
    assert probe(half).duration_seconds == 4.0
    report: Report = check(half)
    assert isinstance(report.measurement, Damaged)
    assert checks(report) == {"decode"}


@pytest.mark.parametrize("share", [0.2, 0.35, 0.5, 0.65, 0.8, 0.9, 0.97, 0.995])
def test_an_mp4_cut_anywhere_fails(tmp_path: Path, share: float) -> None:
    assert not check(cut(clip(tmp_path / "a.mp4", "-movflags", "+faststart"), share)).passed


@pytest.mark.parametrize("share", [0.4, 0.9])
@pytest.mark.parametrize("name", ["a.mkv", "a.avi", "a.mov", "a.webm"])
def test_other_containers_cut_off_fail(tmp_path: Path, name: str, share: float) -> None:
    whole: Path = clip(tmp_path / "whole.mp4")
    options: dict[str, tuple[str, ...]] = {"a.webm": WEBM, "a.mov": ("-c", "copy", "-movflags", "+faststart")}
    ffmpeg("-i", whole, *options.get(name, ("-c", "copy")), tmp_path / name)
    assert check(tmp_path / name).passed
    assert not check(cut(tmp_path / name, share)).passed


def test_the_one_opus_error_that_ffmpeg_8_0_logs_at_the_end_does_not_count() -> None:
    line: str = "[opus @ 000001389fca8c40] [error] Error parsing Opus packet header.\n"
    assert _errors(line) == ()
    assert _errors(line * 2) == ("Error parsing Opus packet header.",)
    other: str = "[vp9 @ 000001389fca8c40] [error] Invalid frame marker\n"
    assert _errors(line + other) == ("Invalid frame marker",)


def test_damaged_opus_data_in_the_middle_fails(tmp_path: Path) -> None:
    clip(tmp_path / "a.mp4")
    ffmpeg("-i", tmp_path / "a.mp4", *WEBM, tmp_path / "a.webm")
    ffmpeg("-i", tmp_path / "a.webm", "-map", "0:a", "-c", "copy", tmp_path / "sound.webm")
    assert check(tmp_path / "sound.webm").passed
    data: bytearray = bytearray((tmp_path / "sound.webm").read_bytes())
    middle: int = len(data) // 2
    data[middle : middle + 400] = b"\xff" * 400
    (tmp_path / "sound.webm").write_bytes(data)
    assert not check(tmp_path / "sound.webm").passed


def test_a_webm_cut_in_half_fails_although_even_xerror_exits_0(tmp_path: Path) -> None:
    clip(tmp_path / "a.mp4")
    ffmpeg("-i", tmp_path / "a.mp4", *WEBM, tmp_path / "a.webm")
    half: Path = cut(tmp_path / "a.webm", 0.5)
    strict: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(half), "-f", "null", "-"], capture_output=True, check=False
    )
    assert strict.returncode == 0
    assert "decode" in checks(check(half))


@pytest.mark.parametrize("name", ["a.wav", "a.flac", "a.mp3"])
def test_sound_files_cut_off_fail(tmp_path: Path, name: str) -> None:
    ffmpeg("-i", clip(tmp_path / "a.mp4"), "-vn", tmp_path / name)
    assert check(tmp_path / name).passed
    assert checks(check(cut(tmp_path / name, 0.5))) & {"decode", "length"}


def test_damage_in_the_middle_fails(tmp_path: Path) -> None:
    whole: Path = clip(tmp_path / "a.mp4")
    data: bytearray = bytearray(whole.read_bytes())
    middle: int = len(data) // 2
    data[middle : middle + 400] = bytes(value ^ 0x5A for value in data[middle : middle + 400])
    (tmp_path / "b.mp4").write_bytes(data)
    assert plain_decode_exit(tmp_path / "b.mp4") == 0
    assert "decode" in checks(check(tmp_path / "b.mp4"))


def test_damage_is_seen_when_ffmpeg_is_told_to_log_in_color(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AV_LOG_FORCE_COLOR", "1")
    half: Path = cut(clip(tmp_path / "a.mp4", "-movflags", "+faststart"), 0.5)
    measurement: Measurement = check(half).measurement
    assert isinstance(measurement, Damaged)
    assert any("NAL" in error or "partial file" in error for error in measurement.errors), measurement.errors
    ffmpeg("-i", clip(tmp_path / "b.mp4"), *WEBM, tmp_path / "b.webm")
    assert isinstance(check(cut(tmp_path / "b.webm", 0.5)).measurement, Damaged)


def test_a_wav_that_was_written_into_a_pipe_passes_once_it_has_its_length(tmp_path: Path) -> None:
    with (tmp_path / "piped.wav").open("wb") as piped:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=2", "-f", "wav", "-"], stdout=piped, check=True)
    assert not check(tmp_path / "piped.wav").passed
    ffmpeg("-i", tmp_path / "piped.wav", "-c", "copy", tmp_path / "a.wav")
    assert check(tmp_path / "a.wav").passed


def test_a_trimmed_copy_is_not_called_cut_off_although_it_holds_more_frames_than_it_shows(tmp_path: Path) -> None:
    ffmpeg("-ss", "1.3", "-i", clip(tmp_path / "a.mp4"), "-c", "copy", tmp_path / "b.mp4")
    report: Report = check(tmp_path / "b.mp4")
    assert report.passed, report.problems
    assert isinstance(report.measurement, Measured) and report.measurement.picture is not None
    assert report.measurement.picture.frames == 81


def test_an_mp4_without_its_index_is_not_measured_and_not_a_pass(tmp_path: Path) -> None:
    with pytest.raises(MediaError, match="moov atom not found"):
        check(cut(clip(tmp_path / "a.mp4"), 0.5))


@pytest.mark.parametrize("content", [b"", b"not a video at all\n" * 100])
def test_something_that_is_no_media_is_not_a_pass(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "a.mp4").write_bytes(content)
    with pytest.raises(MediaError):
        check(tmp_path / "a.mp4")


def test_a_missing_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(MediaError, match="nowhere.mp4 is not a file"):
        check(tmp_path / "nowhere.mp4")


def test_a_video_with_no_frames_is_not_a_pass(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "color=s=64x64:d=0.1", "-frames:v", "0", "-c:v", "ffv1", tmp_path / "a.mkv")
    with pytest.raises(MediaError):
        check(tmp_path / "a.mkv")


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("sys.exit(0)", "could be decoded"),
        # A run that lists frames but says nothing about black, still or silence.
        (
            "for name in sys.argv:\n"
            "    if name.replace('\\\\', '/').endswith(('/all', '/changed', '/sound')):\n"
            "        open(name, 'w').write('#tb 0: 1/30\\n0, 0, 0, 1, 1, 0x0\\n')",
            "did not report on black",
        ),
        ("import time; time.sleep(5)", "took more than 1 s"),
    ],
)
def test_an_ffmpeg_that_measures_nothing_is_not_a_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, reason: str) -> None:
    file: Path = clip(tmp_path / "a.mp4")
    fake_ffmpeg(tmp_path / "bin", body, monkeypatch)
    with pytest.raises(MediaError, match=reason):
        check(file, timeout_seconds=1)
    assert main([str(file), "--timeout", "1"]) == 2


def test_no_ffmpeg_is_said_plainly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    file: Path = clip(tmp_path / "a.mp4")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert main([str(file)]) == 2
    assert "ffprobe was not found on PATH" in capsys.readouterr().err
