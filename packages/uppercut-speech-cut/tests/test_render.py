"""Cuts made with the real ffmpeg, checked by decoding every frame and sample that came out."""

from __future__ import annotations

import os
import shutil
from array import array
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from uppercut_speech_cut import (
    Cut,
    Gap,
    Media,
    Piece,
    Rendered,
    RenderOptions,
    SpeechCutError,
    in_a_row,
    lay_over,
    read_media,
    render_cut,
)

from .media import RATE, frame_numbers, frame_times, run, samples_of, write_talk, write_video

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

NTSC: Final[Fraction] = Fraction(30000, 1001)
FAST: Final[RenderOptions] = RenderOptions(
    encoder=("-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p")
)


def expected_numbers(cut: Cut) -> list[int]:
    """What every frame of the result must show: the number of its source frame, and 0 in a gap."""
    return [
        number
        for part in cut.parts
        for number in ([0] * part.frames if isinstance(part, Gap) else range(part.start + 1, part.end + 1))
    ]


@pytest.fixture
def talk(tmp_path: Path) -> Path:
    """Ten seconds of numbered frames at 29.97 a second, with sound."""
    sound: Path = write_talk(tmp_path / "talk.wav", [(1000, 3000), (4000, 6000), (7000, 9000)], 10_010)
    return write_video(tmp_path / "it's a talk.mp4", 300, NTSC, sound)


@pytest.mark.parametrize("fps", [Fraction(24000, 1001), Fraction(25), NTSC, Fraction(60)])
def test_exactly_the_planned_frames_come_out(tmp_path: Path, fps: Fraction) -> None:
    sound: Path = write_talk(tmp_path / "s.wav", [(200, 900)], 5000)
    source: Path = write_video(tmp_path / "in.mp4", 140, fps, sound)
    cut: Cut = Cut(fps, (Piece("talk", 0, 1), Piece("talk", 3, 40), Piece("talk", 41, 42), Piece("talk", 97, 139)))
    out: Path = tmp_path / "out.mp4"
    result: Rendered = render_cut(cut, {"talk": source}, out, FAST)
    assert frame_numbers(out) == expected_numbers(cut)
    assert frame_times(out) == [frame / fps for frame in range(cut.frames)]
    assert result.frames == cut.frames == 81
    assert abs(len(samples_of(out)) - 81 * RATE / fps) < 2048


def test_pieces_out_of_order_from_two_recordings_with_gaps(tmp_path: Path, talk: Path) -> None:
    other: Path = write_video(tmp_path / "other.mp4", 90, NTSC, write_talk(tmp_path / "o.wav", [(100, 2900)], 3003))
    cut: Cut = Cut(
        NTSC,
        (
            Gap(7),
            Piece("talk", 200, 230),
            Piece("other", 10, 31),
            Piece("talk", 20, 45),
            Piece("talk", 45, 50),
            Gap(1),
            Piece("other", 80, 90),
        ),
    )
    render_cut(cut, {"talk": talk, "other": other}, tmp_path / "out.mp4", FAST)
    assert frame_numbers(tmp_path / "out.mp4") == expected_numbers(cut)
    assert frame_times(tmp_path / "out.mp4") == [frame / NTSC for frame in range(cut.frames)]


def test_hundreds_of_short_pieces_stay_in_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("uppercut_speech_cut.render.MOST_PIECES_IN_A_RUN", 250)
    bursts: list[tuple[int, int]] = [(start, start + 400) for start in range(0, 40_000, 1000)]
    source: Path = write_video(tmp_path / "in.mp4", 1200, NTSC, write_talk(tmp_path / "s.wav", bursts, 40_040))
    cut: Cut = Cut(NTSC, tuple(Piece("talk", 2 * n, 2 * n + 1) for n in range(600)))
    render_cut(cut, {"talk": source}, tmp_path / "out.mp4", FAST)
    assert frame_numbers(tmp_path / "out.mp4") == expected_numbers(cut)
    assert frame_times(tmp_path / "out.mp4") == [frame / NTSC for frame in range(600)]
    assert abs(len(samples_of(tmp_path / "out.mp4")) - 600 * RATE / NTSC) < 2048


def test_every_sample_is_the_right_one_and_joins_fade(tmp_path: Path) -> None:
    source: Path = write_talk(tmp_path / "talk.wav", [(0, 5000)], 5000)
    cut: Cut = Cut(NTSC, (Piece("talk", 10, 41), Gap(3), Piece("talk", 77, 110), Piece("talk", 111, 149)))
    result: Rendered = render_cut(cut, {"talk": source}, tmp_path / "out.wav")
    before, after = samples_of(source), samples_of(tmp_path / "out.wav")
    assert len(after) == round(cut.frames * RATE / NTSC)
    fade: int = RATE * 6 // 1000
    for at, part in cut.placed():
        first, last = round(at * RATE / NTSC), round((at + part.frames) * RATE / NTSC)
        if isinstance(part, Gap):
            assert not any(after[first:last])
            continue
        start: int = round(part.start * RATE / NTSC)
        inside: array[float] = after[first + fade : last - fade]
        assert inside == pytest.approx(before[start + fade : start + last - first - fade], abs=1e-5)
        assert abs(after[first]) < 1e-3 > abs(after[last - 1])
        assert max(map(abs, after[first : first + fade // 8])) < 0.05
    assert result.loud_joins_ms == (1034, 1134, 2236)


def test_sound_past_the_end_of_a_take_is_silent(tmp_path: Path) -> None:
    write_talk(tmp_path / "a.wav", [(0, 1000)], 1000)
    write_talk(tmp_path / "b.wav", [(0, 503)], 503)
    cut: Cut = in_a_row({"a": 1000, "b": 503}, Fraction(100), lead_ms=250, gap_ms=100, tail_ms=70)
    render_cut(cut, {"a": tmp_path / "a.wav", "b": tmp_path / "b.wav"}, tmp_path / "voice.wav")
    voice: array[float] = samples_of(tmp_path / "voice.wav")
    assert len(voice) == (25 + 100 + 10 + 51 + 7) * RATE // 100
    assert not any(voice[: 250 * 48])
    assert not any(voice[(250 + 1000) * 48 : (250 + 1000 + 100) * 48])
    assert any(voice[1400 * 48 : 1401 * 48])
    assert not any(voice[(1350 + 503) * 48 + 1 :])


def test_a_recording_whose_frames_come_at_odd_times(tmp_path: Path) -> None:
    steady: Path = write_video(
        tmp_path / "steady.mp4", 100, Fraction(25), write_talk(tmp_path / "s.wav", [(0, 3900)], 4000)
    )
    odd: Path = tmp_path / "odd.mkv"
    # Drops frames 30 to 34 and every tenth one after 50, the way a phone does, and keeps everyone else's time.
    kept: str = "select='not(between(n,30,34)+gt(n,50)*eq(mod(n,10),0))'"
    run("ffmpeg", "-v", "error", "-i", str(steady), "-vf", kept, "-fps_mode", "vfr", "-c:a", "pcm_s16le", str(odd))
    cut: Cut = Cut(Fraction(25), (Piece("talk", 28, 38), Piece("talk", 57, 64), Piece("talk", 90, 95)))
    render_cut(cut, {"talk": odd}, tmp_path / "out.mp4", FAST)
    # A dropped frame shows the one before it, and nothing after it moves.
    assert frame_numbers(tmp_path / "out.mp4") == [
        *(29, 30, 30, 30, 30, 30, 30, 36, 37, 38),
        *(58, 59, 60, 60, 62, 63, 64),
        *(90, 92, 93, 94, 95),
    ]


def test_picture_that_starts_later_than_the_sound(tmp_path: Path) -> None:
    sound: Path = write_talk(tmp_path / "s.wav", [(1000, 1500), (3000, 3500)], 4000)
    picture: Path = write_video(tmp_path / "p.mp4", 80, Fraction(25))
    late: Path = tmp_path / "late.mp4"
    inputs: list[str] = ["-i", str(sound), "-itsoffset", "0.4", "-i", str(picture)]
    run("ffmpeg", "-v", "error", *inputs, "-c:v", "copy", str(late))
    cut: Cut = Cut(Fraction(25), (Piece("talk", 25, 40), Piece("talk", 75, 85)))
    render_cut(cut, {"talk": late}, tmp_path / "out.mp4", FAST)
    assert frame_numbers(tmp_path / "out.mp4") == [*range(16, 31), *range(66, 76)]


def test_sound_and_picture_stay_together(tmp_path: Path) -> None:
    fps: Fraction = Fraction(50)
    sound: Path = write_talk(tmp_path / "s.wav", [(ms, ms + 100) for ms in range(500, 9500, 1000)], 10_000)
    source: Path = write_video(tmp_path / "in.mp4", 500, fps, sound)
    cut: Cut = Cut(fps, tuple(Piece("talk", 50 * n + 10, 50 * n + 45) for n in (6, 7, 2, 3, 8, 1)))
    render_cut(cut, {"talk": source}, tmp_path / "out.mp4", FAST)
    heard: array[float] = samples_of(tmp_path / "out.mp4")
    numbers: list[int] = frame_numbers(tmp_path / "out.mp4")
    for number, _ in enumerate(cut.parts):
        starts_at: int = number * 35 + 15  # The burst starts 25 frames into its second, 15 after the cut.
        assert (numbers[starts_at] - 1) % 50 == 25
        sample: int = starts_at * RATE // 50
        assert max(map(abs, heard[sample - 960 : sample - 100])) < 0.05 < max(map(abs, heard[sample : sample + 480]))


def test_a_crop_and_recordings_of_different_sizes(tmp_path: Path, talk: Path) -> None:
    small: Path = tmp_path / "small.mp4"
    run("ffmpeg", "-v", "error", "-i", str(talk), "-vf", "scale=128:16", "-c:a", "copy", str(small))
    cut: Cut = Cut(NTSC, (Piece("a", 0, 5), Gap(4), Piece("b", 0, 5)))
    with pytest.raises(SpeechCutError, match="different sizes"):
        render_cut(cut, {"a": talk, "b": small}, tmp_path / "out.mp4", FAST)
    same: RenderOptions = RenderOptions(encoder=FAST.encoder, picture_filter="scale=256:32:flags=neighbor,setsar=1")
    render_cut(cut, {"a": talk, "b": small}, tmp_path / "out.mp4", same)
    assert read_media(tmp_path / "out.mp4").size == (256, 32)
    assert frame_numbers(tmp_path / "out.mp4") == expected_numbers(cut)


@pytest.mark.parametrize("ending", [".m4a", ".mp3", ".flac"])
def test_sound_alone_from_a_video(tmp_path: Path, talk: Path, ending: str) -> None:
    cut: Cut = Cut(NTSC, (Piece("talk", 30, 90), Piece("talk", 120, 180)))
    result: Rendered = render_cut(cut, {"talk": talk}, tmp_path / f"out{ending}")
    assert read_media(result.path).fps is None
    assert abs(read_media(result.path).duration_ms - cut.duration_ms) < 60


def test_works_in_a_folder_with_a_quote_in_its_name(
    tmp_path: Path, talk: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder: Path = tmp_path / ("Ann's 100%, [tmp]" if os.name == "nt" else "Ann's: 100%, \\ [tmp]")
    folder.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(folder))
    cut: Cut = Cut(NTSC, (Piece("talk", 60, 70), Piece("talk", 0, 10)))
    render_cut(cut, {"talk": talk}, folder / "o'ut.mp4", FAST)
    assert frame_numbers(folder / "o'ut.mp4") == expected_numbers(cut)
    assert [path.name for path in folder.iterdir()] == ["o'ut.mp4"]


def test_a_failed_render_leaves_the_old_file_and_nothing_else(tmp_path: Path, talk: Path) -> None:
    folder: Path = tmp_path / "result"
    folder.mkdir()
    out: Path = folder / "out.mp4"
    out.write_text("the last good one", encoding="utf-8")
    broken: Path = tmp_path / "broken.mp4"
    broken.write_bytes(talk.read_bytes()[:20_000])
    cut: Cut = Cut(NTSC, (Piece("talk", 0, 10),))
    lossy: RenderOptions = RenderOptions(encoder=FAST.encoder, picture_filter="select='mod(n,2)'")
    for source, options, says in (
        (broken, FAST, "failed"),
        (tmp_path / "missing.mp4", FAST, "does not exist"),
        (talk, RenderOptions(encoder=("-c:v", "no-such-encoder")), "no-such-encoder"),
        (talk, lossy, "instead of 10"),
    ):
        with pytest.raises(SpeechCutError, match=says):
            render_cut(cut, {"talk": source}, out, options)
        assert out.read_text(encoding="utf-8") == "the last good one"
        assert list(folder.iterdir()) == [out]


@pytest.mark.parametrize("name", ["take.mp3", "take.m4a", "take.mkv"])
def test_a_take_that_is_cut_off_is_an_error_and_not_silence(tmp_path: Path, name: str) -> None:
    """The file still says it is four seconds long, and ffmpeg reads what is there with exit code 0."""
    take: Path = tmp_path / name
    run("ffmpeg", "-i", str(write_talk(tmp_path / "a.wav", [(0, 4000)], 4000)), "-movflags", "+faststart", str(take))
    cut: Cut = in_a_row({"take": read_media(take).duration_ms})
    render_cut(cut, {"take": take}, tmp_path / "voice.wav")
    take.write_bytes(take.read_bytes()[: take.stat().st_size // 2])
    with pytest.raises(SpeechCutError, match="damaged or cut off"):
        render_cut(cut, {"take": take}, tmp_path / "no.wav")
    assert not (tmp_path / "no.wav").exists()


def test_a_cut_past_the_end_of_the_sound_is_an_error(tmp_path: Path) -> None:
    sound: Path = write_talk(tmp_path / "a.wav", [(0, 900)], 1000)
    with pytest.raises(SpeechCutError, match=r"lasts 1\.00 s, and the cut goes on to 2\.00 s"):
        render_cut(Cut(Fraction(1000), (Piece("a", 500, 2000),)), {"a": sound}, tmp_path / "out.wav")


def test_a_film_that_is_cut_off_gets_no_voice(tmp_path: Path, talk: Path) -> None:
    film: Path = tmp_path / "film.mp4"
    run("ffmpeg", "-i", str(talk), "-c", "copy", "-movflags", "+faststart", str(film))
    film.write_bytes(film.read_bytes()[: film.stat().st_size // 2])
    with pytest.raises(SpeechCutError, match=r"film\.mp4 is damaged or cut off"):
        lay_over(write_talk(tmp_path / "voice.wav", [(0, 500)], 500), film, tmp_path / "no.mp4")
    assert not list(tmp_path.glob("*no.*"))


def test_a_cut_past_the_end_of_the_picture_is_an_error(tmp_path: Path, talk: Path) -> None:
    with pytest.raises(SpeechCutError, match=r"lasts 10\.0. s, and the cut goes on to 12\.01 s"):
        render_cut(Cut(NTSC, (Piece("talk", 260, 360),)), {"talk": talk}, tmp_path / "out.mp4", FAST)


def test_refuses_what_cannot_work(tmp_path: Path, talk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sound: Path = write_talk(tmp_path / "only.wav", [(0, 500)], 500)
    cut: Cut = Cut(NTSC, (Piece("talk", 0, 10),))
    for sources, out, says in (
        ({"talk": talk}, talk, "one of the files it is made of"),
        ({}, tmp_path / "out.mp4", "no file was given for talk"),
        ({"talk": sound}, tmp_path / "out.mp4", "not every recording has a picture"),
        ({"talk": talk}, tmp_path / "out.webm", "the ending must be"),
    ):
        with pytest.raises(SpeechCutError, match=says):
            render_cut(cut, sources, out, FAST)
    with pytest.raises(SpeechCutError, match="no pieces"):
        render_cut(Cut(NTSC, (Gap(5),)), {}, tmp_path / "out.wav")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(SpeechCutError, match="not on PATH"):
        render_cut(cut, {"talk": talk}, tmp_path / "out.mp4", FAST)


def test_lays_a_voice_over_a_picture(tmp_path: Path, talk: Path) -> None:
    voice: Path = write_talk(tmp_path / "voice.wav", [(3200, 3800)], 5000)
    media: Media = lay_over(voice, talk, tmp_path / "alone.mp4")
    assert abs(media.duration_ms - 10_010) < 40
    assert frame_numbers(tmp_path / "alone.mp4") == list(range(1, 301))
    alone: array[float] = samples_of(tmp_path / "alone.mp4")
    assert max(map(abs, alone[4200 * 48 : 5800 * 48])) < 0.01
    assert max(map(abs, alone[3300 * 48 : 3700 * 48])) > 0.2
    lay_over(voice, talk, tmp_path / "both.mp4", picture_sound_db=-12)
    both: array[float] = samples_of(tmp_path / "both.mp4")
    assert 0.03 < max(map(abs, both[4200 * 48 : 5800 * 48])) < 0.15
    long_voice: Path = write_talk(tmp_path / "long.wav", [(0, 11_000)], 11_000)
    with pytest.raises(SpeechCutError, match="990 ms longer than the picture"):
        lay_over(long_voice, talk, tmp_path / "no.mp4")
    with pytest.raises(SpeechCutError, match="nothing to use"):
        lay_over(voice, voice, tmp_path / "no.mp4")
    with pytest.raises(SpeechCutError, match="one of the files"):
        lay_over(voice, talk, talk)
    assert not (tmp_path / "no.mp4").exists()
