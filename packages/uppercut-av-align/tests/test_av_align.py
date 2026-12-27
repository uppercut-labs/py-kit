import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from uppercut_av_align import Speech, Window, align, align_files, best_match, decode_mono, describe, fit_windows, write_synced
from uppercut_av_align.cli import align_main, speech_main

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
RATE = 48000


def talk(seconds, seed=3, rate=8000):
    """Syllables of tone and noise at uneven times, like speech."""
    rng = np.random.default_rng(seed)
    x, t = rng.normal(0, 0.0005, int(seconds * rate)), 0.3
    while t < seconds - 0.5:
        n, i, hz = int(rng.uniform(0.08, 0.35) * rate), int(t * rate), rng.uniform(150, 900)
        x[i:i + n] += 0.2 * np.hanning(n) * (np.sin(2 * np.pi * hz * np.arange(n) / rate) + 0.6 * rng.normal(0, 0.6, n))
        t += n / rate + rng.uniform(0.02, 0.4)
    return x


def heard(x, seed=5):
    """The same sound across a room: quieter, with an echo and noise."""
    return 0.3 * x + 0.05 * np.r_[np.zeros(150), x[:-150]] + np.random.default_rng(seed).normal(0, 0.003, len(x))


def voice(spans, seconds, rate=16000, hz=130):
    t = np.arange(int(seconds * rate)) / rate
    buzz = sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 9)) * 0.2
    x = np.random.default_rng(1).normal(0, 0.0005, len(t))
    for a, b in spans:
        x[int(a * rate):int(b * rate)] += buzz[int(a * rate):int(b * rate)]
    return x


def write_wav(path, x, rate=RATE):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def camera_file(path, sound, seconds):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30", "-i", str(sound), "-t", str(seconds),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(path)], check=True)
    return path


def frame_hashes(path):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"], capture_output=True, check=True).stdout


def test_known_shift():
    x = talk(24)
    found = align(heard(np.r_[np.zeros(int(2.35 * 8000)), x][:len(x)]), x)
    assert found.kind == "one offset"
    assert found.offset == pytest.approx(2.35, abs=0.002)
    assert found.recording_only == ((21.65, 24.0),)
    assert found.reference_only == ((0.0, 2.35),)


def test_short_clip_inside_a_long_recording():
    x = talk(300)
    found = align(heard(x)[200 * 8000:215 * 8000], x)
    assert found.kind == "one offset"
    assert found.offset == pytest.approx(-200, abs=0.002)
    assert found.recording_only == ((0, 200.0), (215.0, 300.0))


def test_drifting_clock_is_not_taken_for_one_offset():
    x = talk(60)
    t = np.arange(len(x)) / 8000
    found = align(heard(np.interp((t - 1.0) / 1.001, t, x, left=0, right=0)), x)
    assert found.kind == "steady drift"
    assert found.ppm == pytest.approx(1000, abs=40)
    assert found.offset == pytest.approx(1.0, abs=0.004)


def test_clock_that_jumps_is_uneven_and_located():
    x = talk(40)
    found = align(heard(np.r_[x[:160000], np.zeros(960), x[160000:]][:len(x)]), x)
    assert found.kind == "uneven"
    before, after = found.jump
    assert after.offset - before.offset == pytest.approx(0.12, abs=0.005)
    assert before.at < 20 < after.at + 4
    with pytest.raises(ValueError, match="split the recording"):
        write_synced("a.mov", "b.wav", found, "c.mov")


def test_different_recordings_are_refused():
    with pytest.raises(ValueError, match="do not sound alike|windows matched"):
        align(talk(12, 8), talk(12, 9))


def test_fit_windows_needs_three():
    with pytest.raises(ValueError, match="only 2 windows"):
        fit_windows([Window(0, 1, 1), Window(5, 1, 1)])


def test_best_match_ignores_level_and_polarity():
    x = talk(4)
    i, score = best_match(-0.1 * x[8000:12000], x)
    assert i == 8000
    assert score > 0.999
    assert best_match(x, x[:100]) == (0, 0.0)


@needs_ffmpeg
def test_files_and_synced_output(tmp_path, capsys):
    x = talk(20, rate=RATE)
    late = np.r_[np.zeros(int(1.5 * RATE)), x][:len(x)]
    camera = camera_file(tmp_path / "camera.mov", write_wav(tmp_path / "scratch.wav", heard(late)), 15)
    mic, out, report = write_wav(tmp_path / "mic.wav", x), tmp_path / "synced.mov", tmp_path / "align.json"
    assert align_main([str(camera), str(mic), "--out", str(out), "--json", str(report)]) == 0
    assert "NO PICTURE for 13.50-20.00 s" in capsys.readouterr().out
    assert json.loads(report.read_text(encoding="utf-8"))["offset"] == pytest.approx(1.5, abs=0.002)
    assert frame_hashes(out) == frame_hashes(camera)
    again = align_files(out, mic)
    assert again.kind == "one offset"
    assert again.offset == pytest.approx(1.5, abs=0.002)


@needs_ffmpeg
def test_cli_reports_a_file_without_sound(tmp_path, capsys):
    silent = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1", str(silent)], check=True)
    assert align_main([str(silent), str(silent)]) == 1
    assert "has no sound" in capsys.readouterr().err
    assert len(decode_mono(silent, 8000)) == 0
    with pytest.raises(RuntimeError, match="could not read"):
        decode_mono(tmp_path / "missing.wav", 8000)


def test_speech_runs_pauses_and_breath():
    x = voice([(0.4, 1.0), (1.05, 1.5), (3.0, 3.5)], 4)
    breath = slice(int(2.0 * 16000), int(2.5 * 16000))
    x[breath] += np.random.default_rng(2).normal(0, 0.008, 8000)
    speech = Speech(x)
    assert speech.runs(0, 4) == [pytest.approx((0.4, 1.5), abs=0.02), pytest.approx((3.0, 3.5), abs=0.02)]
    assert speech.pause_at(2.2) == pytest.approx((1.5, 3.0), abs=0.02)
    assert speech.pause_at(0.7) is None
    assert speech.first(1.6, 2.9) is None
    assert speech.last(0, 4) == pytest.approx(3.5, abs=0.02)
    assert len(speech.runs(0, 4, min_pause=0.02)) == 3


def test_fit_words_moves_times_onto_the_voice():
    words = [{"s": 0.05, "e": 1.0, "w": "first"}, {"s": 1.65, "e": 3.4, "w": "second"}, {"s": 3.6, "e": 3.8, "w": "silent"}]
    moved = Speech(voice([(0.4, 1.0), (2.0, 2.5)], 4)).fit_words(words)
    assert [m.word["w"] for m in moved] == ["first", "second"]
    assert moved[1].start == 1.65
    assert words[0]["s"] == pytest.approx(0.4, abs=0.03)
    assert (words[1]["s"], words[1]["e"]) == (pytest.approx(2.0, abs=0.03), pytest.approx(2.55, abs=0.03))
    assert (words[2]["s"], words[2]["e"]) == (3.6, 3.8)


def fitted(words, spans, seconds=8):
    words = [{"s": s, "e": e, "w": w} for s, e, w in words]
    moved = Speech(voice(spans, seconds)).fit_words(words)
    return words, [m.word["w"] for m in moved]


def test_a_word_stamped_in_the_pause_before_its_sound_moves_onto_it():
    said = [(0.3, 1.4, "time."), (4.78, 5.22, "You"), (5.22, 5.46, "only"), (5.46, 5.72, "need"), (5.72, 6.9, "tools.")]
    (_, you, only, need, _), moved = fitted(said, [(0.3, 1.4), (5.23, 6.9)])
    assert you["s"] == pytest.approx(5.23, abs=0.03)
    assert you["e"] - you["s"] >= 0.05
    assert only["s"] >= you["e"]
    assert only["e"] - only["s"] >= 0.05
    assert (need["s"], need["e"]) == (5.46, 5.72)
    assert moved == ["You", "only"]


def test_two_words_stamped_in_one_pause_share_the_sound_after_it_in_order():
    (_, so, you, need), _ = fitted([(0.3, 1.4, "time."), (4.5, 4.8, "So"), (4.8, 5.2, "you"), (5.2, 6.9, "need")], [(0.3, 1.4), (5.23, 6.9)])
    assert so["s"] == pytest.approx(5.23, abs=0.03)
    assert so["s"] < so["e"] <= you["s"] < you["e"] <= need["s"] < need["e"]


def test_words_on_their_sound_and_words_far_from_any_keep_their_times():
    on_their_sound = [(0.3, 0.8, "Save"), (0.8, 1.4, "time."), (2.2, 2.4, "You"), (2.4, 4.0, "only")]
    assert fitted(on_their_sound, [(0.3, 1.4), (2.2, 4.0)])[1] == []
    assert fitted([(0.3, 1.4, "time."), (2.0, 2.4, "Wait,"), (5.23, 6.9, "so")], [(0.3, 1.4), (5.23, 6.9)])[1] == []


def test_empty_samples():
    speech = Speech(np.zeros(0, np.float32))
    assert speech.runs(0, 1) == []
    assert speech.duration == 0


def test_describe_marks_voice_and_silence():
    top, levels = describe(Speech(voice([(0.2, 0.4)], 0.5)), 0, 0.5)
    assert top[9:].startswith("..........")
    assert "VVVVVVVVVV" in top
    assert "130" in top or "129" in top or "131" in top
    assert len(levels) == 9 + 50


@needs_ffmpeg
def test_speech_cli(tmp_path, capsys):
    path = write_wav(tmp_path / "v.wav", voice([(0.4, 1.0)], 2, RATE))
    assert speech_main([str(path)]) == 0
    a, b = capsys.readouterr().out.strip().split("-")
    assert (float(a), float(b)) == (pytest.approx(0.4, abs=0.03), pytest.approx(1.0, abs=0.03))
    assert speech_main([str(path), "0.3-0.5"]) == 0
    assert "== 0.30-0.50" in capsys.readouterr().out
