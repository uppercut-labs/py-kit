"""Real mixes, decoded again and measured pitch by pitch."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from numpy.typing import NDArray
from uppercut_ffmpeg_loudness import Measure, apply_gain, limiter_filter, measure
from uppercut_media_check import probe
from uppercut_voice_bed_mix import Bed, Effect, Mix, Mixed, MixError, Span, put_in_video, read_plan, render
from uppercut_voice_bed_mix.cli import main

from .sounds import BED_HZ, EFFECT_HZ, RATE, VOICE_HZ, Levels, decode, speech, tone, write

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

SECONDS: Final[float] = 18
SPANS: Final[Sequence[tuple[float, float]]] = ((3, 5), (5.6, 8), (12, 15))


@pytest.fixture
def voice(tmp_path: Path) -> Path:
    return write(tmp_path / "voice.wav", speech(SPANS, SECONDS))


@pytest.fixture
def bed(tmp_path: Path) -> Path:
    """Shorter than the mix, and much louder than it should be."""
    return write(tmp_path / "bed.wav", tone(BED_HZ, 7, 0.8))


def test_the_mix_has_its_loudness_and_its_peak(tmp_path: Path, voice: Path, bed: Path) -> None:
    result: Mixed = render(Mix(voice, beds=(Bed(bed),)), tmp_path / "mix.wav")
    after: Measure = measure(tmp_path / "mix.wav")
    assert after.integrated == pytest.approx(-14, abs=0.5) and after.true_peak <= -1
    assert result.loudness == after
    assert len(decode(tmp_path / "mix.wav")) == SECONDS * RATE


def test_the_speech_is_found_and_the_bed_makes_room_without_pumping(tmp_path: Path, voice: Path, bed: Path) -> None:
    result: Mixed = render(Mix(voice, beds=(Bed(bed),)), tmp_path / "mix.wav")
    assert [tuple(span) for span in result.speech] == [pytest.approx((3, 8), abs=0.1), pytest.approx((12, 15), abs=0.1)]
    level: Levels = Levels(tmp_path / "mix.wav", BED_HZ)
    open_level: float = level.at(9.5, 11.5)
    assert level.at(3.2, 5) == pytest.approx(open_level - 12, abs=1)
    assert level.at(12.2, 14.8) == pytest.approx(open_level - 12, abs=1)
    # Between two sentences, and under every syllable, it stays where it is.
    steps: list[float] = [level.at(start / 10, start / 10 + 0.1) for start in range(32, 80)]
    assert max(steps) - min(steps) < 0.7
    # It is down when the first word starts.
    assert level.at(2.98, 3.03) == pytest.approx(open_level - 12, abs=1)


def test_the_bed_is_as_far_under_the_voice_as_asked(tmp_path: Path, voice: Path, bed: Path) -> None:
    render(
        Mix(voice, beds=(Bed(bed, under_voice_db=15, fade_in_seconds=0, fade_out_seconds=0),)),
        tmp_path / "mix.wav",
        stems=tmp_path / "stems",
    )
    gap: Path = tmp_path / "gap.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-ss", "9.5", "-t", "2", "-i", str(tmp_path / "stems" / "bed.wav"), str(gap)], check=True)
    assert measure(tmp_path / "stems" / "voice.wav").integrated - measure(gap).integrated == pytest.approx(15, abs=0.5)


def test_given_speech_is_used_instead_of_what_is_heard(tmp_path: Path, voice: Path, bed: Path) -> None:
    render(Mix(voice, beds=(Bed(bed, fade_in_seconds=0),), speech=(Span(9, 11),)), tmp_path / "mix.wav")
    level: Levels = Levels(tmp_path / "mix.wav", BED_HZ)
    assert level.at(9.2, 10.8) == pytest.approx(level.at(3.2, 7) - 12, abs=1)


def test_a_bed_that_is_too_short_starts_over(tmp_path: Path, voice: Path, bed: Path) -> None:
    render(Mix(voice, beds=(Bed(bed, fade_in_seconds=0, fade_out_seconds=0),), speech=(Span(0, 1),)), tmp_path / "mix.wav")
    level: Levels = Levels(tmp_path / "mix.wav", BED_HZ)
    assert level.at(16, 17.5) == pytest.approx(level.at(3, 6), abs=0.5)


def test_beds_and_effects_are_where_they_were_put(tmp_path: Path, voice: Path, bed: Path) -> None:
    ding: Path = write(tmp_path / "ding.wav", tone(EFFECT_HZ, 0.5, 0.3))
    mix: Mix = Mix(
        voice,
        beds=(Bed(bed, start=8.5, end=11.5, fade_in_seconds=0.2, fade_out_seconds=0.2),),
        effects=(Effect(ding, 10, clears_bed=True), Effect(ding, 16.5, gain_db=-12)),
    )
    render(mix, tmp_path / "mix.wav")
    ding_level: Levels = Levels(tmp_path / "mix.wav", EFFECT_HZ)
    bed_level: Levels = Levels(tmp_path / "mix.wav", BED_HZ)
    assert ding_level.at(10.05, 10.45) - ding_level.at(16.55, 16.95) == pytest.approx(12, abs=0.5)
    assert ding_level.at(9.5, 9.9) < ding_level.at(10.05, 10.45) - 40
    assert bed_level.at(7.5, 8.4) < -60 and bed_level.at(11.7, 12.5) < -60
    assert bed_level.at(9.75, 9.95) < bed_level.at(8.8, 9.4) - 30


def test_a_mono_voice_keeps_its_level_beside_a_stereo_one(tmp_path: Path) -> None:
    samples: NDArray[np.float64] = speech(SPANS, SECONDS)
    mono: Path = write(tmp_path / "mono.wav", samples)
    both: Path = write(tmp_path / "stereo.wav", np.repeat(samples, 2), channels=2)
    for source in (mono, both):
        render(Mix(source), tmp_path / f"{source.stem}-mix.wav", stems=tmp_path / source.stem)
    peaks: list[float] = [float(np.abs(decode(tmp_path / name / "voice.wav")).max()) for name in ("mono", "stereo")]
    assert peaks[0] == pytest.approx(peaks[1], rel=0.01) and peaks[0] == pytest.approx(0.3, rel=0.05)


def test_a_peaky_voice_still_reaches_the_loudness_with_its_peaks_held(tmp_path: Path) -> None:
    samples: NDArray[np.float64] = speech(SPANS, SECONDS, 0.1)
    samples[::RATE] = 0.9  # One click a second, 19 dB over the voice.
    result: Mixed = render(Mix(write(tmp_path / "voice.wav", samples)), tmp_path / "mix.wav")
    after: Measure = measure(tmp_path / "mix.wav")
    assert after.integrated == pytest.approx(-14, abs=0.5) and after.true_peak <= -1
    assert result.limited_db > 5


def movie(folder: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d={SECONDS}", "-f", "lavfi", "-i", f"sine=1000:d={SECONDS}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(folder / "movie.mp4")],
        check=True,
    )  # fmt: skip
    return folder / "movie.mp4"


def packets(path: Path) -> str:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-c", "copy", "-f", "md5", "-"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_the_sound_goes_into_a_video_without_touching_the_picture(tmp_path: Path, voice: Path, bed: Path) -> None:
    render(Mix(voice, beds=(Bed(bed),)), tmp_path / "mix.wav")
    source: Path = movie(tmp_path)
    loudness: Measure = put_in_video(source, tmp_path / "mix.wav", tmp_path / "out.mp4")
    assert loudness.integrated == pytest.approx(-14, abs=1) and loudness.true_peak <= -1
    assert packets(tmp_path / "out.mp4") == packets(source)
    assert Levels(tmp_path / "out.mp4", VOICE_HZ).at(3.5, 4.5) > Levels(tmp_path / "out.mp4", 1000).at(3.5, 4.5) + 20
    assert probe(tmp_path / "out.mp4").is_faststart


def test_peaks_that_the_encoder_raises_are_brought_back_under_the_limit(tmp_path: Path) -> None:
    """Drum hits that AAC overshoots by 3 dB, also after they were limited to the ceiling."""
    at: NDArray[np.float64] = np.arange(int(SECONDS * RATE)) / RATE
    noise: NDArray[np.float64] = np.random.default_rng(2).uniform(-1, 1, len(at))
    hits: NDArray[np.float64] = np.clip(noise * np.exp(-(at % 0.5) * 60) * 4, -1, 1) * 0.4
    hot: Path = write(tmp_path / "hot.wav", hits + speech(SPANS, SECONDS, 0.4))
    apply_gain(hot, tmp_path / "limited.m4a", 0, extra_filters=[limiter_filter(-1)], bitrate=96_000)
    assert measure(tmp_path / "limited.m4a").true_peak > 0
    after: Measure = put_in_video(movie(tmp_path), hot, tmp_path / "out.mp4", bitrate=96_000)
    assert after == measure(tmp_path / "out.mp4")
    assert after.true_peak <= -1 and after.integrated == pytest.approx(measure(hot).integrated, abs=0.5)


def test_sound_shorter_or_longer_than_the_picture_ends_with_it(tmp_path: Path) -> None:
    source: Path = movie(tmp_path)
    for seconds in (SECONDS - 4, SECONDS + 4):
        sound: Path = write(tmp_path / "sound.wav", speech([(1, 12)], seconds))
        put_in_video(source, sound, tmp_path / "out.mp4")
        assert len(decode(tmp_path / "out.mp4")) / RATE == pytest.approx(SECONDS, abs=0.1)


def test_mixes_that_cannot_be_made_say_why_and_leave_no_file(tmp_path: Path, voice: Path, bed: Path) -> None:
    silent: Path = write(tmp_path / "silent.wav", np.zeros(RATE * 5))
    video_only: Path = tmp_path / "mute.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x64:d=1", str(video_only)], check=True)
    out: Path = tmp_path / "mix.wav"
    cases: list[tuple[Mix, str]] = [
        (Mix(silent), "is silent"),
        (Mix(tmp_path / "gone.wav"), "not a file"),
        (Mix(video_only), "no sound"),
        (Mix(voice, beds=(Bed(silent),)), "silent where it is used"),
        (Mix(voice, beds=(Bed(bed, start=20),)), "no room"),
        (Mix(voice, beds=(Bed(bed, offset_seconds=9),)), "only 7.0 s long"),
        (Mix(voice, effects=(Effect(bed, 19),)), "outside the mix"),
    ]
    for mix, reason in cases:
        with pytest.raises(MixError, match=reason):
            render(mix, out)
    assert not out.exists() and not list(tmp_path.glob("*.partial*"))


def test_what_goes_into_a_mix_is_never_written_over(tmp_path: Path, voice: Path, bed: Path, capsys: pytest.CaptureFixture[str]) -> None:
    film: Path = movie(tmp_path)
    plan: Path = tmp_path / "plan.json"
    plan.write_text('{"voice": "voice.wav", "beds": [{"file": "bed.wav"}]}', encoding="utf-8")
    (tmp_path / "same.wav").hardlink_to(bed)  # As BED.WAV is, on a disk that ignores case.
    before: dict[str, bytes] = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    for arguments in (
        ["--out", str(voice)],
        ["--out", str(tmp_path / "same.wav")],
        ["--out", str(tmp_path / "mix.wav"), "--stems", str(tmp_path)],
        ["--into", str(film), "--out", str(film)],
        ["--into", str(film), "--out", str(voice)],
    ):
        assert main([str(plan), *arguments]) == 1
        assert "nothing was written" in capsys.readouterr().err
        assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
    with pytest.raises(MixError, match="nothing was written"):
        put_in_video(film, voice, voice)


def test_one_file_can_be_used_more_than_once(tmp_path: Path, voice: Path, bed: Path) -> None:
    render(Mix(voice, beds=(Bed(bed, end=5), Bed(bed, start=9))), tmp_path / "mix.wav")
    assert (tmp_path / "mix.wav").is_file()


@pytest.mark.parametrize("name", ["voice.flac", "voice.mp3", "voice.wav"])
def test_a_voice_file_that_is_cut_off_is_refused(tmp_path: Path, voice: Path, name: str) -> None:
    (tmp_path / "cut").mkdir()
    cut: Path = tmp_path / "cut" / name
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(voice), str(cut)], check=True)
    data: bytes = cut.read_bytes()
    cut.write_bytes(data[: len(data) // 2])
    with pytest.raises(MixError, match="cut off"):
        render(Mix(cut), tmp_path / "mix.wav")


def test_a_video_as_the_voice(tmp_path: Path) -> None:
    """Its sound is used, and one that is damaged is refused."""
    source: Path = movie(tmp_path)
    render(Mix(source), tmp_path / "mix.wav")
    assert len(decode(tmp_path / "mix.wav")) / RATE == pytest.approx(SECONDS, abs=0.05)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-movflags", "+faststart", str(tmp_path / "front.mp4")], check=True
    )
    data: bytes = (tmp_path / "front.mp4").read_bytes()
    (tmp_path / "front.mp4").write_bytes(data[: len(data) // 2])
    with pytest.raises(MixError, match="front.mp4"):
        render(Mix(tmp_path / "front.mp4"), tmp_path / "cut.wav")
    assert not (tmp_path / "cut.wav").exists()


def test_a_plan_from_another_folder(
    tmp_path: Path, voice: Path, bed: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    plan: Path = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({
            "voice": "voice.wav", "speech": [[3, 8], [12, 15]], "ducking": {"depth_db": 9},
            "beds": [{"file": "bed.wav", "from": 1, "to": 17, "under_voice_db": 12, "fade_in": 1}],
            "effects": [{"file": "bed.wav", "at": 9, "gain_db": -30}],
        }), encoding="utf-8",
    )  # fmt: skip
    assert main([str(plan), "--out", str(tmp_path / "mix.wav"), "--loudness", "-16"]) == 0
    said: str = capsys.readouterr().out
    assert "-16.0 LUFS" in said and "the bed is down for 3.00-8.00, 12.00-15.00 s" in said
    assert main([str(plan), "--into", str(movie(tmp_path)), "--out", str(tmp_path / "out.mp4")]) == 0
    assert probe(tmp_path / "out.mp4").video is not None


@pytest.mark.parametrize(
    ("plan", "reason"),
    [
        ("[]", "not an object"),
        ("{", "cannot be read"),
        ("{}", "voice is missing"),
        ('{"voice": "a.wav", "bed": []}', "bed is not known"),
        ('{"voice": "a.wav", "beds": [{"file": "b.wav", "gain": 3}]}', "bed 1: gain is not known"),
        ('{"voice": "a.wav", "beds": [{"file": "b.wav", "from": "1"}]}', "bed 1: from is not a number"),
        ('{"voice": "a.wav", "duration": NaN}', "duration is not a number"),
        ('{"voice": "a.wav", "speech": [[4, 2]]}', "speech 1 ends before it starts"),
        ('{"voice": "a.wav", "effects": [{"file": "b.wav"}]}', "effect 1: at is missing"),
        ('{"voice": "a.wav", "ducking": {"release": 9}}', "ducking: shortest_gap_seconds"),
    ],
)
def test_a_wrong_plan_says_where(tmp_path: Path, plan: str, reason: str, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "plan.json").write_text(plan, encoding="utf-8")
    assert main([str(tmp_path / "plan.json"), "--out", str(tmp_path / "x.wav")]) == 1
    assert reason in capsys.readouterr().err


def test_a_target_that_is_no_level_is_a_wrong_command(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        main([str(tmp_path / "plan.json"), "--out", str(tmp_path / "x.wav"), "--loudness", "nan"])
    assert stopped.value.code == 2


def test_the_defaults_of_a_plan_are_those_of_the_library(tmp_path: Path) -> None:
    (tmp_path / "plan.json").write_text('{"voice": "v.wav", "beds": [{"file": "b.wav"}]}', encoding="utf-8")
    assert read_plan(tmp_path / "plan.json") == Mix(tmp_path / "v.wav", beds=(Bed(tmp_path / "b.wav"),))


def test_a_name_that_the_terminal_cannot_show(tmp_path: Path, voice: Path) -> None:
    file: Path = tmp_path / "\u590f.wav"
    plan: Path = tmp_path / "plan.json"
    plan.write_text(json.dumps({"voice": voice.name}), encoding="utf-8")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_voice_bed_mix", str(plan), "--out", str(file)],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "\\u590f.wav: " in done.stdout
    assert "the bed is down" not in done.stdout
