"""The cases that any reader of chapter files has to answer the same, and what only this package can do."""

import json
import os
import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path
from typing import Final

import jsonschema
import pytest
from uppercut_chapter_file import (
    Chapter,
    ChapterFile,
    ChapterFileError,
    Encoder,
    Note,
    TimelineProblem,
    chapters_from_media,
    chapters_from_text,
    chapters_to_text,
    format_chapter_file,
    format_time,
    parse_chapter_file,
    parse_time,
    timeline_problems,
)

TESTS: Final[Path] = Path(__file__).parent
SCHEMA: Final[dict[str, object]] = json.loads(
    files("uppercut_chapter_file").joinpath("chapter-file-1.schema.json").read_text(encoding="utf-8")
)


def read_cases(name: str) -> list[dict[str, object]]:
    file: object = json.loads((TESTS / "cases" / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(file, dict)
    cases: object = file["cases"]
    assert isinstance(cases, list) and cases
    return cases


def by_name(case: dict[str, object]) -> str:
    return str(case["name"])


def plain_chapter(chapter: Chapter) -> dict[str, object]:
    return {
        "name": chapter.name,
        "start_ms": chapter.start_ms,
        "end_ms": chapter.end_ms,
        "output_name": chapter.output_name,
    }


def fits_schema(text: str) -> bool:
    try:
        jsonschema.Draft202012Validator(SCHEMA).validate(json.loads(text))
    except (ValueError, jsonschema.ValidationError):
        return False
    return True


@pytest.mark.parametrize("case", read_cases("files"), ids=by_name)
def test_files(case: dict[str, object]) -> None:
    text: str = str(case["text"])
    assert fits_schema(text) is case["fits_json_schema"]
    if "error" in case:
        with pytest.raises(ChapterFileError) as caught:
            parse_chapter_file(text)
        assert {"rule": caught.value.rule, "where": caught.value.where} == case["error"]
        return
    file: ChapterFile = parse_chapter_file(text.encode())
    assert [plain_chapter(chapter) for chapter in file.chapters] == case["chapters"]
    assert [{"rule": note.rule, "where": note.where} for note in file.notes] == case["notes"]
    empty_output: dict[str, object] = {"folder": None, "naming_pattern": None}
    assert vars(file.output) == case.get("output", empty_output)
    assert vars(file.encoder) == case.get("encoder", vars(Encoder()))
    duration_ms: object = case.get("duration_ms")
    assert duration_ms is None or isinstance(duration_ms, int)
    found: list[TimelineProblem] = timeline_problems(file.chapters, duration_ms)
    assert [{"rule": problem.rule, "chapter": problem.chapter} for problem in found] == case["timeline"]

    # What can be written reads back the same, and fits the schema. What cannot is refused.
    if file.notes and file.notes[0].rule == "output-folder" or timeline_problems(file.chapters):
        with pytest.raises(ValueError):
            format_chapter_file(file)
    else:
        written: str = format_chapter_file(file)
        assert parse_chapter_file(written) == ChapterFile(file.chapters, file.output, file.encoder)
        assert fits_schema(written)


@pytest.mark.parametrize("case", read_cases("conversions"), ids=by_name)
def test_conversions(case: dict[str, object]) -> None:
    duration_ms: object = case.get("duration_ms")
    assert duration_ms is None or isinstance(duration_ms, int)

    def read() -> list[Chapter]:
        if "media" in case:
            return chapters_from_media(case["media"], duration_ms)
        assert duration_ms is not None
        return chapters_from_text(str(case["text"]), duration_ms)

    if case.get("error"):
        with pytest.raises(ValueError):
            read()
        return
    chapters: list[Chapter] = read()
    assert [[chapter.name, chapter.start_ms, chapter.end_ms] for chapter in chapters] == case["chapters"]
    if case["youtube_text"] is None:
        with pytest.raises(ValueError, match="YouTube|0:00"):
            chapters_to_text(chapters)
    else:
        assert chapters_to_text(chapters) == case["youtube_text"]


def test_a_file_is_laid_out_in_one_way() -> None:
    written: str = (TESTS / "cases" / "written.json").read_text(encoding="utf-8")
    assert fits_schema(written)
    assert format_chapter_file(parse_chapter_file(written)) == written


@pytest.mark.parametrize(
    "file",
    [
        ChapterFile(()),
        ChapterFile((Chapter(" ", 0, 5000),)),
        ChapterFile((Chapter("One", 0, 5000),), encoder=Encoder(crf=52)),
        ChapterFile((Chapter("One", 5000, 5000),)),
        ChapterFile((Chapter("Part \ud83d", 0, 5000),)),
        ChapterFile(tuple(Chapter("One", index * 1000, index * 1000 + 1000) for index in range(256))),
    ],
)
def test_nothing_is_written_that_no_reader_takes(file: ChapterFile) -> None:
    with pytest.raises(ValueError):
        format_chapter_file(file)


def test_a_hundred_thousand_times_survive_the_text() -> None:
    for time_ms in range(0, 400_000_000, 3_989):
        assert parse_time(format_time(time_ms)) == (time_ms, None)


def test_bytes_that_are_not_utf_8_are_not_json() -> None:
    with pytest.raises(ChapterFileError) as caught:
        parse_chapter_file('{"chapters":[{"name":"é","start":0,"end":5000}]}'.encode("latin-1"))
    assert caught.value.rule == "not-json"


def run(
    *arguments: str | Path, given: str = "", environment: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "uppercut_chapter_file.cli", *map(str, arguments)],
        input=given,
        capture_output=True,
        text=True,
        check=False,
        encoding="utf-8",
        env=os.environ | (environment or {}),
    )


def test_check_says_what_is_wrong(tmp_path: Path) -> None:
    good: Path = tmp_path / "good.json"
    good.write_text(format_chapter_file(ChapterFile((Chapter("One", 0, 30_000),))), encoding="utf-8")
    ran: subprocess.CompletedProcess[str] = run("check", good, "--duration", "30")
    assert (ran.returncode, ran.stdout) == (0, f"{good}: ok\n")
    old: Path = tmp_path / "old.json"
    old.write_text('{"output":{"folder":"D:\\\\clips"},"chapters":[{"name":"One","start":"0","end":"900"}]}', encoding="utf-8")
    ran = run("check", good, old, "--duration", "0.5", "--youtube")
    assert ran.returncode == 1
    assert ran.stdout.splitlines() == [
        f"{good}: past-the-end: chapters[0]: ends after the recording does",
        f"{good}: youtube: 1 chapter, and YouTube wants 3 or more",
        f"{old}: older form: output-folder: output.folder",
        f"{old}: older form: milliseconds-as-text: chapters[0].start",
        f"{old}: older form: milliseconds-as-text: chapters[0].end",
        f"{old}: too-short: chapters[0]: shorter than a second",
        f"{old}: past-the-end: chapters[0]: ends after the recording does",
        f"{old}: youtube: 1 chapter, and YouTube wants 3 or more",
        f'{old}: youtube: "One" is 0 s, and YouTube wants 10 or more',
    ]
    cut: Path = tmp_path / "cut.json"
    cut.write_text('{"chapters":[', encoding="utf-8")
    ran = run("check", cut)
    assert ran.returncode == 1
    assert ran.stdout.startswith(f"{cut}: not-json: not JSON")


@pytest.mark.parametrize(
    "arguments",
    [(), ("check",), ("check", "/no/such/file"), ("check", "x", "--duration", "soon"), ("convert", "x", "--to", "srt")],
)
def test_wrong_usage_ends_with_2(arguments: tuple[str, ...]) -> None:
    ran: subprocess.CompletedProcess[str] = run(*arguments)
    assert ran.returncode == 2
    assert "chapter-file" in ran.stderr


def test_convert_goes_round(tmp_path: Path) -> None:
    text: str = "0:00 Opening\n1:15 Middle\n8:42 Finale «é»\n"
    ran: subprocess.CompletedProcess[str] = run("convert", "-", "--duration", "785.25", given=text)
    assert ran.returncode == 0
    file: Path = tmp_path / "chapters.json"
    file.write_text(ran.stdout, encoding="utf-8")
    assert parse_chapter_file(file.read_bytes()).chapters[-1] == Chapter("Finale «é»", 522_000, 785_250)
    assert run("convert", file, "--to", "youtube").stdout == text
    ran = run("convert", "-", given=text)
    assert ran.returncode == 1
    assert "--duration" in ran.stderr


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ('{"chapters":[{"name":"One","start":0,"end":5000},]}', "not JSON"),
        ('{"chapters":[{"start_time":0,"end_time":20,"title":"Part \\ud83d"}]}', "holds half a character"),
        ('{"_type":"video","chapters":null}', "no chapters in there"),
        ('{"chapters":' + "[" * 100_000, "nested too deep"),
    ],
    ids=["a comma too many", "half a character", "no chapters", "nested without end"],
)
def test_convert_says_what_is_wrong_with_json(given: str, said: str) -> None:
    ran: subprocess.CompletedProcess[str] = run("convert", "-", given=given)
    assert ran.returncode == 1
    assert ran.stderr.startswith("chapter-file: -: ") and said in ran.stderr


def test_a_file_name_the_terminal_cannot_show(tmp_path: Path) -> None:
    file: Path = tmp_path / "夏.json"
    file.write_text('{"chapters":[{"name":"One","start":0,"end":5000}]}', encoding="utf-8")
    ran: subprocess.CompletedProcess[str] = run("check", file, environment={"PYTHONIOENCODING": "ascii"})
    assert (ran.returncode, ran.stdout) == (0, f"{tmp_path}{os.sep}\\u590f.json: ok\n")


def test_chapters_of_a_real_recording(tmp_path: Path) -> None:
    ffmpeg: str | None = shutil.which("ffmpeg")
    ffprobe: str | None = shutil.which("ffprobe")
    if ffmpeg is None or ffprobe is None:
        pytest.skip("needs ffmpeg and ffprobe")
    metadata: Path = tmp_path / "metadata.txt"
    metadata.write_text(
        ";FFMETADATA1\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=12500\ntitle=Verse\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=12500\nEND=30000\ntitle=Chorus\n",
        encoding="utf-8",
    )
    song: Path = tmp_path / "song.m4a"
    sound: list[str] = ["-f", "lavfi", "-i", "sine=duration=30"]
    subprocess.run(
        [ffmpeg, "-v", "error", *sound, "-i", metadata, "-map_metadata", "1", "-map", "0", song], check=True
    )
    probed: subprocess.CompletedProcess[str] = subprocess.run(
        [ffprobe, "-v", "error", "-show_chapters", "-of", "json", song], capture_output=True, text=True, check=True
    )
    ran: subprocess.CompletedProcess[str] = run("convert", "-", given=probed.stdout)
    assert ran.returncode == 0, ran.stderr
    assert parse_chapter_file(ran.stdout).chapters == (Chapter("Verse", 0, 12_500), Chapter("Chorus", 12_500, 30_000))


def test_notes_are_what_an_older_file_did() -> None:
    file: ChapterFile = parse_chapter_file('{"chapters":[{"name":"One","start":"0:5","end":"0:10"}]}')
    assert file.notes == (Note("loose-time", "chapters[0].start"),)
    assert parse_chapter_file(format_chapter_file(file)).notes == ()
