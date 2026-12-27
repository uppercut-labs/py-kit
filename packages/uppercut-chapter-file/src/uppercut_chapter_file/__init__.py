"""Chapters of recorded songs and videos: one file format, and the ways in and out of it.

The rule is in the README. The cases in the tests are what a reader in any language must answer.
"""

from uppercut_chapter_file.convert import chapters_from_media, chapters_from_text, chapters_to_text, text_problems
from uppercut_chapter_file.model import (
    SCHEMA_URL,
    Chapter,
    ChapterFile,
    ChapterFileError,
    Encoder,
    ErrorRule,
    Note,
    NoteRule,
    Output,
)
from uppercut_chapter_file.reader import parse_chapter_file, parse_time, read_chapters
from uppercut_chapter_file.timeline import TimelineProblem, TimelineRule, timeline_problems
from uppercut_chapter_file.writer import format_chapter_file, format_time

__all__ = [
    "SCHEMA_URL",
    "Chapter",
    "ChapterFile",
    "ChapterFileError",
    "Encoder",
    "ErrorRule",
    "Note",
    "NoteRule",
    "Output",
    "TimelineProblem",
    "TimelineRule",
    "chapters_from_media",
    "chapters_from_text",
    "chapters_to_text",
    "format_chapter_file",
    "format_time",
    "parse_chapter_file",
    "parse_time",
    "read_chapters",
    "text_problems",
    "timeline_problems",
]
