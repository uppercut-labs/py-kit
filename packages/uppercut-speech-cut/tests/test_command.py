"""Saved plans and the command line."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Final

import pytest
from uppercut_speech_cut import Cut, Gap, Piece, Plan, Removal, SavedCut, SpeechCutError, read_media, read_plan, write_plan
from uppercut_speech_cut.cli import main
from uppercut_transcript import TranscriptError, read_captions, read_transcript, write_words

from .media import frame_numbers, words_at, write_talk, write_video

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

BURSTS: Final[list[tuple[int, int]]] = [(500, 900), (1000, 1400), (1900, 2200), (2700, 3100), (5000, 5400)]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A folder with a six second talk and its word times."""
    sound: Path = write_talk(tmp_path / "sound.wav", BURSTS, 6000)
    write_video(tmp_path / "talk.mp4", 150, Fraction(25), sound)
    write_words(tmp_path / "words.json", words_at("We go um right now.", BURSTS))
    return tmp_path


def test_a_plan_survives_a_round_trip_and_moves_with_its_recording(tmp_path: Path) -> None:
    cut: Cut = Cut(Fraction(30000, 1001), (Piece("talk", 3, 9), Gap(2)))
    removal: Removal = Removal(0, 100, "filler", "um \u2013 \u201cyes\u201d")
    plan: Plan = Plan(cut, (), (removal,), (), (5,))
    (tmp_path / "plans").mkdir()
    write_plan(tmp_path / "plans" / "cut.json", plan, {"talk": tmp_path / "talk.mp4"})
    (tmp_path / "plans").rename(tmp_path / "moved")
    saved: SavedCut = read_plan(tmp_path / "moved" / "cut.json")
    assert saved.cut == cut
    assert saved.sources["talk"].resolve() == tmp_path.resolve() / "talk.mp4"


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        '{"fps": "25"}',
        '{"fps": "0", "sources": {}, "parts": []}',
        '{"fps": "25/0", "sources": {}, "parts": []}',
        '{"fps": "25", "sources": {}, "parts": [{"source": "a", "start": 1.5, "end": 3}]}',
        '{"fps": "25", "sources": {}, "parts": [{"source": "a", "start": 5, "end": 3}]}',
        '{"fps": "25", "sources": {}, "parts": [], "words": "none"}',
    ],
)
def test_refuses_a_broken_plan(tmp_path: Path, content: str) -> None:
    (tmp_path / "cut.json").write_text(content, encoding="utf-8")
    with pytest.raises(SpeechCutError, match=r"cut\.json"):
        read_plan(tmp_path / "cut.json")


def test_plan_then_render_with_captions(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plan: str = str(folder / "cut.json")
    assert main(["plan", str(folder / "talk.mp4"), plan, "--words", str(folder / "words.json")]) == 0
    said: list[str] = capsys.readouterr().out.splitlines()
    # The sound went through AAC, which can move an edge by one step of 10 ms.
    assert re.fullmatch(r"cut     0:00\.00 to 0:00\.(29|30|31), 0\.3 s, silence at the start", said[0])
    assert re.fullmatch(r"cut     0:01\.5[456] to 0:02\.5[345], 1\.0 s, filler: um", said[1])
    assert re.fullmatch(r"cut     0:03\.2[456] to 0:04\.8[456], 1\.6 s, pause", said[2])
    assert said[-1] == "0:06.00 becomes 0:03.12 in 3 pieces"
    out: Path = folder / "out.mp4"
    captions: list[str] = ["--captions", str(folder / "out.srt"), "--captions", str(folder / "out.json")]
    assert (
        main(["render", plan, str(out), *captions, "--encoder", "-c:v libx264 -preset veryfast -pix_fmt yuv420p"]) == 0
    )
    assert frame_numbers(out) == [*range(8, 40), *range(64, 83), *range(122, 149)]
    assert read_transcript(folder / "out.json").text == "We go right now."
    assert [cue.text for cue in read_captions(folder / "out.srt")] == ["We go right now."]
    assert read_captions(folder / "out.srt")[0].start_ms == 220


def test_command_takes_marks_and_selections(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plan: str = str(folder / "cut.json")
    base: list[str] = ["plan", str(folder / "talk.mp4"), plan, "--words", str(folder / "words.json")]
    assert main([*base, "--remove", "0:02.6-0:03.2", "--protect", "1.8-2.3", "--fps", "50"]) == 0
    assert read_plan(Path(plan)).cut.fps == 50
    assert [word.text for word in read_plan(Path(plan)).words] == ["We", "go", "um", "now."]
    assert main([*base, "--select", "5-5.5", "--select", "0.4-1.5"]) == 0
    assert [word.text for word in read_plan(Path(plan)).words] == ["now.", "We", "go"]
    assert "2 pieces" in capsys.readouterr().out


def test_render_says_when_a_join_has_sound_on_it(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_plan(
        folder / "cut.json",
        Plan(Cut(Fraction(25), (Piece("talk", 0, 15), Piece("talk", 30, 60))), (), (), (), ()),
        {"talk": folder / "talk.mp4"},
    )
    assert main(["render", str(folder / "cut.json"), str(folder / "out.wav")]) == 1
    assert "listen to the join at 0:00.60" in capsys.readouterr().out
    assert (folder / "out.wav").exists()


def test_lays_takes_on_a_track_and_over_a_video(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    takes: list[str] = [str(write_talk(folder / f"{n}.wav", [(100, 900)], 1000)) for n in (1, 2)]
    assert main(["lay", str(folder / "voice.wav"), *takes, "--lead", "0.5", "--gap", "0.25", "--tail", "0"]) == 0
    assert read_media(folder / "voice.wav").duration_ms == 2750
    assert (
        main(["lay", str(folder / "video.mp4"), *takes, "--at", "0.5,0:04.1", "--over", str(folder / "talk.mp4")]) == 0
    )
    assert frame_numbers(folder / "video.mp4") == list(range(1, 151))
    assert not list(folder.glob(".*"))
    capsys.readouterr()
    for wrong, says in (
        (["--at", "1"], "1 times for 2 takes"),
        (["--at", "0,0.5"], "starts 500 ms before"),
        (["--at", "0,5.5", "--over", str(folder / "talk.mp4")], "500 ms longer than the picture"),
    ):
        assert main(["lay", str(folder / "no.mp4" if "--over" in wrong else folder / "no.wav"), *takes, *wrong]) == 2
        assert says in capsys.readouterr().err
    assert not list(folder.glob("*no.*"))


def test_nothing_is_ever_written_over_what_it_is_made_of(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    talk: str = str(folder / "talk.mp4")
    words: str = str(folder / "words.json")
    plan: str = str(folder / "cut.json")
    (folder / "same.mp4").hardlink_to(folder / "talk.mp4")  # As TALK.MP4 is, on a disk that ignores case.
    assert main(["plan", talk, plan, "--words", words]) == 0
    before: dict[str, bytes] = {path.name: path.read_bytes() for path in folder.iterdir()}
    for arguments in (
        ["plan", talk, talk],
        ["plan", talk, str(folder / "same.mp4")],
        ["plan", talk, words, "--words", words],
        ["render", plan, talk],
        ["render", plan, str(folder / "same.mp4")],
        ["render", plan, str(folder / "out.wav"), "--captions", plan],
        ["lay", talk, talk, "--at", "0", "--over", str(folder / "other.mp4")],
        ["lay", str(folder / "sound.wav"), str(folder / "sound.wav")],
    ):
        capsys.readouterr()
        assert main(arguments) == 2
        assert "one of the files it is made of" in capsys.readouterr().err
        assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


@pytest.mark.skipif(os.name == "nt", reason="Windows allows no colon in a name")
def test_takes_whose_names_look_like_an_address_or_an_option(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(folder)
    for name in ("12:30.wav", "-take.wav"):
        write_talk(folder / name, [(100, 900)], 1000)
    assert main(["lay", "4:5.wav", "--gap", "0", "--lead", "0", "--tail", "0", "--", "12:30.wav", "-take.wav"]) == 0
    assert read_media(Path("4:5.wav")).duration_ms == 2000


def test_command_says_what_it_could_not_do(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (folder / "phrases.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
    talk: str = str(folder / "talk.mp4")
    plan: str = str(folder / "cut.json")
    for arguments, says in (
        (["plan", str(folder / "none.mp4"), plan], "does not exist"),
        (["plan", talk, plan, "--words", str(folder / "phrases.srt")], "no word times"),
        (["plan", talk, plan, "--silence-db", "-90"], "no silence to cut in"),
        (["render", plan, str(folder / "out.mp4")], "cut.json"),
    ):
        assert main(arguments) == 2
        assert says in capsys.readouterr().err
    assert main(["plan", talk, plan]) == 0
    assert main(["render", plan, str(folder / "o.wav"), "--captions", str(folder / "o.srt")]) == 2
    assert "no words" in capsys.readouterr().err
    assert not (folder / "o.wav").exists()
    for wrong in (
        ["--remove", "5"],
        ["--remove", "a-b"],
        ["--remove", "5-inf"],
        ["--max-pause", "nan"],
        ["--lead=-1"],
        ["--fps", "x"],
    ):
        with pytest.raises(SystemExit):
            main(["plan", talk, plan, *wrong])


def test_a_plan_is_plain_json(folder: Path) -> None:
    assert main(["plan", str(folder / "talk.mp4"), str(folder / "cut.json")]) == 0
    value: dict[str, object] = json.loads((folder / "cut.json").read_text(encoding="utf-8"))
    assert list(value) == ["fps", "sources", "parts", "removed", "suggested", "hard_cuts_ms", "words"]
    assert value["sources"] == {"talk": "talk.mp4"}
    with pytest.raises(TranscriptError):
        read_transcript(folder / "sound.wav")


def test_runs_as_a_command() -> None:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_speech_cut", "--help"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 0
    assert "lay narration takes" in done.stdout


def test_a_plan_on_another_drive_names_the_whole_path(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(path: object, start: object) -> str:
        raise ValueError("path is on mount 'E:', start on mount 'C:'")

    monkeypatch.setattr("uppercut_speech_cut.files.os.path.relpath", refuse)
    assert main(["plan", str(folder / "talk.mp4"), str(folder / "cut.json")]) == 0
    assert read_plan(folder / "cut.json").sources["talk"].samefile(folder / "talk.mp4")


@pytest.mark.parametrize("content", ["[" * 100_000, '{"fps": ' + "9" * 5000 + "}"], ids=["nested without end", "a number without end"])
def test_a_plan_that_python_cannot_hold(tmp_path: Path, content: str) -> None:
    (tmp_path / "cut.json").write_text(content, encoding="utf-8")
    assert main(["render", str(tmp_path / "cut.json"), str(tmp_path / "a.wav")]) == 2


def test_a_word_that_the_terminal_cannot_show(folder: Path) -> None:
    words: Path = folder / "odd.json"
    words.write_text(re.sub(r'"text": "[^"]*"', '"text": "\u590f"', (folder / "words.json").read_text(encoding="utf-8")), encoding="utf-8")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_speech_cut", "plan", str(folder / "talk.mp4"), str(folder / "cut.json"), "--words", str(words), "--remove", "0-1.5"],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "marked: \\u590f" in done.stdout
