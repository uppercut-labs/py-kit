"""Writing a chapter file."""

import json

from uppercut_chapter_file.model import SCHEMA_URL, Chapter, ChapterFile
from uppercut_chapter_file.reader import read_chapters
from uppercut_chapter_file.timeline import TimelineProblem, timeline_problems


def format_chapter_file(file: ChapterFile) -> str:
    """The JSON text, ending in a newline, with every time as HH:MM:SS.mmm.

    Raises `ChapterFileError` for a value no reader takes, and `ValueError` for chapters that overlap or are too short,
    or for an output folder that is a path. A file that was read with such a folder needs it changed first.
    """
    document: dict[str, object] = {"$schema": SCHEMA_URL, "version": 1}
    output: dict[str, object] = _given({"folder": file.output.folder, "namingPattern": file.output.naming_pattern})
    if output:
        document["output"] = output
    encoder: dict[str, object] = _given(
        {
            "crf": file.encoder.crf,
            "cq": file.encoder.cq,
            "preset": file.encoder.preset,
            "threads": file.encoder.threads,
        }
    )
    if encoder:
        document["encoder"] = encoder
    document["chapters"] = [_chapter(chapter) for chapter in file.chapters]
    again: ChapterFile = read_chapters(document)
    if again.notes:
        raise ValueError(f"{again.notes[0].where} is one folder name beside the recording, not {file.output.folder!r}")
    problems: list[TimelineProblem] = timeline_problems(file.chapters)
    if problems:
        raise ValueError(str(problems[0]))
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def format_time(time_ms: int) -> str:
    seconds, milliseconds = divmod(time_ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"


def _chapter(chapter: Chapter) -> dict[str, object]:
    fields: dict[str, object] = {
        "name": chapter.name,
        "start": format_time(chapter.start_ms),
        "end": format_time(chapter.end_ms),
    }
    return fields | _given({"outputName": chapter.output_name})


def _given(fields: dict[str, object]) -> dict[str, object]:
    return {name: value for name, value in fields.items() if value is not None}
