"""The sound, read with the real ffmpeg, and the command line."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Final

import pytest
from uppercut_speech_check import Levels, Limits, SpeechCheckError, SpeechReport, check_speech, read_levels
from uppercut_speech_check.cli import main
from uppercut_transcript import Word

from .sound import write_bursts

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

SCRIPT: Final[list[str]] = ["one two three four five six"]
WORDS: Final[list[Word]] = [Word(word, 0, 1) for word in SCRIPT[0].split()]


def problems(path: Path, limits: Limits | None = None) -> list[tuple[str, int]]:
    report: SpeechReport = check_speech(SCRIPT, WORDS, read_levels(path), limits=limits or Limits())
    return [(problem.kind, problem.at_ms) for problem in report.sound]


@pytest.mark.parametrize(("rate", "channels"), [(48000, 1), (44100, 2), (22050, 1), (8000, 2)])
def test_levels_are_in_step_with_the_recording(tmp_path: Path, rate: int, channels: int) -> None:
    path: Path = write_bursts(tmp_path / "a.wav", [(500, 1500), (1700, 2400)], 3000, rate=rate, channels=channels)
    levels: Levels = read_levels(path)
    assert levels.duration_ms == 3000
    assert len(levels.db) == 300
    assert levels.sound(-45) == (500, 2400)
    assert levels.silences(-45, 100) == ((0, 500), (1500, 1700), (2400, 3000))
    assert levels.silences(-45, 201) == ((0, 500), (2400, 3000))
    assert levels.db[100] == pytest.approx(-13.5, abs=0.5)
    assert levels.loudest(1500, 1700) < -60 < levels.loudest(1500, 1710)


def test_a_good_take_has_no_problem(tmp_path: Path) -> None:
    report: SpeechReport = check_speech(
        SCRIPT, WORDS, read_levels(write_bursts(tmp_path / "a.wav", [(300, 2700)], 3000))
    )
    assert report.passed
    assert report.pace_wpm == pytest.approx(150)


@pytest.mark.parametrize(
    ("bursts", "duration_ms", "expected"),
    [
        ([(0, 2400)], 3000, [("clipped start", 0)]),
        ([(600, 3000)], 3000, [("clipped end", 3000)]),
        ([(2100, 4500)], 6700, [("silence at the start", 0), ("silence at the end", 4500)]),
        ([(100, 700), (2900, 3000)], 3100, [("pause", 700)]),
        ([], 1000, [("silent", 0)]),
        ([(100, 1500)], 1600, [("fast", 100)]),
        ([(100, 3900)], 4000, [("slow", 100)]),
    ],
)
def test_names_each_problem(
    tmp_path: Path, bursts: list[tuple[int, int]], duration_ms: int, expected: list[tuple[str, int]]
) -> None:
    assert problems(write_bursts(tmp_path / "a.wav", bursts, duration_ms)) == expected


def test_a_flattened_wave_is_clipping_and_a_loud_one_is_not(tmp_path: Path) -> None:
    assert problems(write_bursts(tmp_path / "loud.wav", [(100, 2500)], 2600, level=0.99, room_db=-90)) == []
    assert problems(write_bursts(tmp_path / "flat.wav", [(100, 2500)], 2600, level=1.6)) == [("clipping", 100)]


def test_single_samples_at_full_scale_are_not_clipping(tmp_path: Path) -> None:
    path: Path = write_bursts(tmp_path / "peaks.wav", [(100, 2500)], 2600)
    data: bytearray = bytearray(path.read_bytes())
    for index in range(44 + 2 * 1600, len(data) - 3200, 200):
        data[index : index + 2] = (32767).to_bytes(2, "little")
    path.write_bytes(data)
    assert problems(path) == []


def test_sound_that_ffmpeg_cannot_decode_is_an_error(tmp_path: Path) -> None:
    path: Path = write_bursts(tmp_path / "a.wav", [(100, 2500)], 2600)
    data: bytes = path.read_bytes()
    path.write_bytes(data[:20] + b"\x34\x12" + data[22:])  # A format number that belongs to nothing.
    with pytest.raises(SpeechCheckError, match="ffmpeg could not read"):
        read_levels(path)


@pytest.mark.parametrize("name", ["a.wav", "a.flac", "a.mp3", "a.m4a", "a.mkv", "a.mp4"])
def test_a_recording_that_is_cut_off_is_an_error_and_not_a_shorter_one(tmp_path: Path, name: str) -> None:
    """ffmpeg exits with 0 for each of these."""
    source: Path = write_bursts(tmp_path / "source.wav", [(300, 5000)], 6000)
    picture: list[str] = ["-f", "lavfi", "-i", "testsrc2=s=64x64:d=6"] if name in ("a.mkv", "a.mp4") else []
    front: list[str] = ["-movflags", "+faststart"] if name in ("a.m4a", "a.mp4") else []
    subprocess.run(["ffmpeg", "-v", "error", *picture, "-i", source, *front, tmp_path / name], check=True)
    assert read_levels(tmp_path / name).duration_ms == pytest.approx(6000, abs=60)
    data: bytes = (tmp_path / name).read_bytes()
    (tmp_path / name).write_bytes(data[: len(data) // 4 * 2])
    with pytest.raises(SpeechCheckError, match="damaged or cut off"):
        read_levels(tmp_path / name)


def test_a_wav_that_was_written_into_a_pipe_is_whole(tmp_path: Path) -> None:
    """Its header cannot say how long it is, as in what many speech services send."""
    source: Path = write_bursts(tmp_path / "source.wav", [(300, 900)], 1000)
    with (tmp_path / "piped.wav").open("wb") as piped:
        subprocess.run(["ffmpeg", "-v", "error", "-i", source, "-f", "wav", "-"], check=True, stdout=piped)
    assert read_levels(tmp_path / "piped.wav").duration_ms == 1000


def test_a_name_that_looks_like_an_address_or_an_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("-take.wav",) if os.name == "nt" else ("12:30.wav", "-take.wav"):
        write_bursts(tmp_path / name, [(300, 900)], 1000)
        assert read_levels(Path(name)).duration_ms == 1000


def test_the_sound_of_a_video_and_of_a_compressed_file(tmp_path: Path) -> None:
    source: Path = write_bursts(tmp_path / "a.wav", [(300, 2700)], 3000)
    video: Path = tmp_path / "it's a video.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=25:d=3", "-i", str(source), str(video)],
        check=True,
    )
    assert problems(video) == []


def test_files_that_cannot_be_checked(tmp_path: Path) -> None:
    whole: Path = write_bursts(tmp_path / "a.wav", [(300, 900)], 1000)
    (tmp_path / "empty.wav").write_bytes(b"")
    (tmp_path / "header.wav").write_bytes(whole.read_bytes()[:44])
    (tmp_path / "text.wav").write_text("not sound", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", str(tmp_path / "mute.mp4")],
        check=True,
    )
    for name in ("empty.wav", "header.wav", "text.wav", "mute.mp4", "missing.wav"):
        with pytest.raises(SpeechCheckError):
            read_levels(tmp_path / name)


def test_says_when_ffmpeg_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path: Path = write_bursts(tmp_path / "a.wav", [(300, 900)], 1000)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(SpeechCheckError, match="not on PATH"):
        read_levels(path)


@pytest.fixture
def take(tmp_path: Path) -> list[str]:
    """A script, the words heard for it and the recording, as command line arguments."""
    script: Path = tmp_path / "script.txt"
    script.write_text("We sold 16 units.\n\nAsked Kemeny about it.\n", encoding="utf-8")
    heard: list[dict[str, str | float]] = [
        {"text": word, "start": 0.3 + n * 0.3, "end": 0.5 + n * 0.3}
        for n, word in enumerate(["We", "sold", "sixteen", "units.", "Asked", "Kimmeny", "about", "it."])
    ]
    words: Path = tmp_path / "heard.json"
    words.write_text(json.dumps(heard), encoding="utf-8")
    audio: Path = write_bursts(tmp_path / "take.wav", [(300, 3300)], 3600)
    return [str(script), str(words), "--audio", str(audio)]


def test_command_reports_what_to_record_again(
    take: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*take, "--json", str(tmp_path / "report.json")]) == 1
    assert capsys.readouterr().out == (
        "FAIL 3: Asked Kemeny about it.\n"
        '  0:01.8 name: "Kimmeny" instead of "Kemeny"\n'
        "2 lines, 1 failed (3), 160 words a minute\n"
    )
    report: object = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert isinstance(report, dict)
    assert report["passed"] is False
    assert report["failed"][0]["line"] == {"identifier": "3", "text": "Asked Kemeny about it."}


def test_command_passes_with_an_accepted_spelling(take: list[str], tmp_path: Path) -> None:
    flat: Path = tmp_path / "same.json"
    flat.write_text('{"Kimmeny": "Kemeny"}', encoding="utf-8")
    assert main([*take, "--same-as", str(flat)]) == 0
    glossary: Path = tmp_path / "glossary.json"
    glossary.write_text('{"terms": [{"canonical": "Kemeny", "variants": ["Kimney", "Kimmeny"]}]}', encoding="utf-8")
    assert main([*take, "--same-as", str(glossary)]) == 0
    assert main([*take, "--same-as", str(glossary), "--pace", "170-200"]) == 1


def test_command_reads_a_script_with_its_own_numbers(take: list[str], tmp_path: Path) -> None:
    script: Path = tmp_path / "narration.json"
    script.write_text('{"sentences": [{"i": 7, "text": "We sold 16 units. Asked Kimmeny."}]}', encoding="utf-8")
    assert main([str(script), take[1]]) == 0
    script.write_text('["We sold 17 units."]', encoding="utf-8")
    assert main([str(script), take[1]]) == 1


@pytest.mark.parametrize("wrong", [["--max-pause", "nan"], ["--max-pause", "-1"], ["--max-pause", "inf"]])
def test_command_refuses_a_pause_that_is_no_time(take: list[str], wrong: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main([*take, *wrong])
    assert stopped.value.code == 2


def test_command_cannot_check_a_pace_that_is_no_number(take: list[str]) -> None:
    assert main([*take, "--pace", "nan-nan"]) == 2


@pytest.mark.parametrize(
    ("file", "content"),
    [
        ("script.txt", ""),
        ("script.json", "{}"),
        ("script.json", '[{"id": 1}]'),
        ("script.json", "[1, "),
        ("heard.json", "[["),
        ("heard.srt", "1\n00:00:01,000 --> 00:00:02,000\nno word times\n"),
        ("same.json", '{"a": 1}'),
        ("same.json", '{"terms": ["a"]}'),
    ],
)
def test_command_cannot_check_a_broken_input(
    take: list[str], tmp_path: Path, file: str, content: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path: Path = tmp_path / file
    path.write_text(content, encoding="utf-8")
    arguments: list[str] = {
        "script": [str(path), *take[1:]],
        "heard": [take[0], str(path)],
        "same": [*take, "--same-as", str(path)],
    }[path.stem]
    assert main(arguments) == 2
    assert capsys.readouterr().err.startswith("speech-check: ")


def test_a_recording_shorter_than_a_millisecond_is_no_crash(tmp_path: Path) -> None:
    with wave.open(str(tmp_path / "a.wav"), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(48000)
        file.writeframes(b"\x00\x40" * 20)
    assert not check_speech(SCRIPT, WORDS, read_levels(tmp_path / "a.wav")).passed


@pytest.mark.parametrize("content", ["[" * 100_000, "[" + "9" * 5000 + "]"], ids=["nested without end", "a number without end"])
def test_json_that_python_cannot_hold_is_exit_2(take: list[str], tmp_path: Path, content: str) -> None:
    path: Path = tmp_path / "odd.json"
    path.write_text(content, encoding="utf-8")
    assert main([str(path), *take[1:]]) == 2
    assert main([take[0], str(path)]) == 2


def test_a_word_that_the_terminal_cannot_show(tmp_path: Path) -> None:
    (tmp_path / "script.txt").write_text("We asked Kemeny.\n", encoding="utf-8")
    (tmp_path / "heard.json").write_text('[["We", 0, 1], ["asked", 1, 2], ["\u590f", 2, 3]]', encoding="utf-8")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_speech_check", str(tmp_path / "script.txt"), str(tmp_path / "heard.json")],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (1, "")
    assert '"\\u590f" instead of "Kemeny."' in done.stdout
