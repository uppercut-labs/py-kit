"""Files, word times inside WebVTT, and the command line."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest
from uppercut_transcript import (
    Cue,
    Transcript,
    TranscriptError,
    Word,
    ass_time,
    parse_vtt_transcript,
    read_captions,
    read_transcript,
    write_captions,
    write_words,
)
from uppercut_transcript.cli import main

ROLLING: Final[str] = """WEBVTT

00:00:01.000 --> 00:00:04.000
 
one<00:00:01.500><c> two three</c><00:00:02.500><c> four</c>

00:00:03.000 --> 00:00:03.010
one two three four
 

00:00:03.010 --> 00:00:05.000
one two three four
five
"""

HEARD: Final[list[dict[str, str | float]]] = [
    {"text": "Salt", "start": 59.0, "end": 59.4},
    {"text": "&", "start": 59.4, "end": 59.5},
    {"text": "pepa.", "start": 59.5, "end": 59.9996},
    {"text": "Done.", "start": 60.5, "end": 61.0},
]


@pytest.fixture
def heard(tmp_path: Path) -> Path:
    path: Path = tmp_path / "it's heard.json"
    path.write_text(json.dumps(HEARD), encoding="utf-8")
    return path


def test_word_times_inside_webvtt_lines_become_words() -> None:
    found: Transcript = parse_vtt_transcript(ROLLING)
    assert [(word.text, word.start_ms, word.end_ms) for word in found.words] == [
        ("one", 1000, 1500),
        ("two", 1500, 1900),
        ("three", 1900, 2500),
        ("four", 2500, 3010),
        ("five", 3010, 5000),
    ]
    assert found.text == "one two three four five"


def test_words_survive_a_round_trip(tmp_path: Path) -> None:
    words: tuple[Word, ...] = (Word("caf\u00e9", 0, 59999, 0.5), Word('"ok"', 60000, 60001))
    write_words(tmp_path / "w.json", words)
    assert read_transcript(tmp_path / "w.json").words == words
    write_words(tmp_path / "none.json", ())
    assert read_transcript(tmp_path / "none.json") == Transcript(())


@pytest.mark.parametrize("ending", [".srt", ".vtt", ".SRT"])
def test_captions_survive_a_round_trip(tmp_path: Path, ending: str) -> None:
    cues: tuple[Cue, ...] = (Cue(0, 59999, ("a < b & c", "two")), Cue(60000, 3600000, ("last",)))
    path: Path = tmp_path / f"c{ending}"
    write_captions(path, cues)
    assert read_captions(path) == cues
    assert read_transcript(path).phrases == cues


def test_ffmpeg_reads_both_files_to_the_same_times(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    cues: tuple[Cue, ...] = (Cue(500, 59999, ("Salt & pepper < 3",)), Cue(60000, 3600500, ("one", "two")))
    for ending in (".srt", ".vtt"):
        write_captions(tmp_path / f"c{ending}", cues)
        command: list[str] = ["ffmpeg", "-v", "error", "-i", str(tmp_path / f"c{ending}"), "-f", "srt", "-"]
        read_back: Path = tmp_path / f"back{ending}.srt"
        read_back.write_text(
            subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8").stdout,
            encoding="utf-8",
        )
        assert [(cue.start_ms, cue.end_ms) for cue in read_captions(read_back)] == [(500, 59999), (60000, 3600500)]
        assert "Salt & pepper < 3" in read_back.read_text(encoding="utf-8")


def test_ass_times_carry_into_the_next_minute() -> None:
    assert [ass_time(ms) for ms in (0, 59994, 59995, 3661230)] == [
        "0:00:00.00",
        "0:00:59.99",
        "0:01:00.00",
        "1:01:01.23",
    ]


def test_nothing_is_written_when_the_captions_are_wrong(tmp_path: Path) -> None:
    path: Path = tmp_path / "keep.srt"
    path.write_text("before", encoding="utf-8")
    with pytest.raises(TranscriptError):
        write_captions(path, [Cue(5, 5, ("a",))])
    assert path.read_text(encoding="utf-8") == "before"
    with pytest.raises(TranscriptError):
        write_captions(tmp_path / "c.txt", [Cue(0, 5, ("a",))])
    with pytest.raises(TranscriptError):
        read_captions(tmp_path / "c.txt")


@pytest.mark.parametrize(
    ("name", "content", "says"),
    [
        ("cut.json", b'[{"text": "a", "sta', "not JSON"),
        ("cut.srt", b"1\n00:00:01,000 --> 00:0", "cut.srt: line 2"),
        ("latin.srt", b"1\n00:00:01,000 --> 00:00:02,000\ncaf\xe9\n", "not UTF-8"),
        ("other.vtt", b"<html>", "WEBVTT"),
        ("huge.json", b'[{"text": "a", "start": 0, "end": 1' + b"0" * 400 + b"}]", "end is too large"),
    ],
)
def test_a_damaged_file_is_named(tmp_path: Path, name: str, content: bytes, says: str) -> None:
    (tmp_path / name).write_bytes(content)
    with pytest.raises(TranscriptError, match=says):
        read_transcript(tmp_path / name)


def test_command_writes_captions_with_fixes(heard: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    targets: list[str] = [str(tmp_path / name) for name in ("o.srt", "o.vtt", "o.json")]
    assert main(["write", str(heard), *targets, "--fix", "pepa=pepper"]) == 0
    assert capsys.readouterr().out.split() == targets
    assert (tmp_path / "o.srt").read_text(encoding="utf-8") == (
        "1\n00:00:59,000 --> 00:01:00,000\nSalt & pepper.\n\n2\n00:01:00,500 --> 00:01:01,000\nDone.\n"
    )
    assert "Salt &amp; pepper." in (tmp_path / "o.vtt").read_text(encoding="utf-8")
    assert read_transcript(tmp_path / "o.json").text == "Salt & pepper. Done."
    assert main(["write", str(tmp_path / "o.srt"), str(tmp_path / "again.vtt")]) == 0
    assert (tmp_path / "again.vtt").read_bytes() == (tmp_path / "o.vtt").read_bytes()


def test_command_checks_a_file(heard: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path: Path = tmp_path / "o.srt"
    assert main(["write", str(heard), str(path)]) == 0
    assert main(["check", str(path)]) == 0
    assert "2 captions, up to 00:01:01,000" in capsys.readouterr().out
    assert main(["check", str(path), "--max-cps", "11"]) == 1
    assert capsys.readouterr().out == "00:00:59,000 12 characters a second: Salt & pepa.\n"
    path.write_text("", encoding="utf-8")
    assert main(["check", str(path)]) == 1
    path.write_text("1\n00:00:60,000 --> 00:01:02,000\nlate\n", encoding="utf-8")
    assert main(["check", str(path)]) == 1
    assert "'00:00:60,000' is not a caption time" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        ["write", "missing.json", "o.srt"],
        ["write", "HEARD", "o.srt", "--fix", "no equals sign"],
        ["write", "HEARD", "o.srt", "--max-chars", "3"],
        ["write", "HEARD", "o.txt"],
        ["check", "missing.srt"],
    ],
)
def test_command_says_what_it_could_not_do(
    heard: Path, tmp_path: Path, arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    paths: list[str] = [str(heard) if part == "HEARD" else part for part in arguments]
    paths = [str(tmp_path / part) if part in ("o.srt", "o.txt") else part for part in paths]
    assert main(paths) == 2
    assert capsys.readouterr().err.startswith("transcript: ")
    assert not (tmp_path / "o.srt").exists()


def test_runs_as_a_module() -> None:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_transcript", "--help"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 0
    assert "Exit code 0" in done.stdout


@pytest.mark.parametrize("content", ["[" * 100_000, "[" + "9" * 5000 + "]"], ids=["nested without end", "a number without end"])
def test_json_that_python_cannot_hold_is_an_error_like_any_other(tmp_path: Path, content: str) -> None:
    (tmp_path / "odd.json").write_text(content, encoding="utf-8")
    with pytest.raises(TranscriptError, match="odd.json: not JSON"):
        read_transcript(tmp_path / "odd.json")


def test_a_caption_that_the_terminal_cannot_show(tmp_path: Path) -> None:
    (tmp_path / "a.srt").write_text("1\n00:00:00,000 --> 00:00:00,100\n\u590f\u590f\u590f\u590f\n", encoding="utf-8")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_transcript", "check", str(tmp_path / "a.srt"), "--max-cps", "17"],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (1, "")
    assert "40 characters a second: \\u590f" in done.stdout
