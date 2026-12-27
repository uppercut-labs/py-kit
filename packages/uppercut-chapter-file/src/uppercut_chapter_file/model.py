"""What a chapter file holds."""

from dataclasses import dataclass, field
from typing import Final, Literal, TypeAlias

SCHEMA_URL: Final[str] = "https://vidchopper.app/schemas/chapter-config/v1/schema.json"

ErrorRule: TypeAlias = Literal[
    "not-json",
    "not-an-object",
    "unknown-field",
    "missing-field",
    "wrong-type",
    "blank",
    "version",
    "out-of-range",
    "no-chapters",
    "time",
    "end-before-start",
]
"""Why a file cannot be read. The shared cases use the same names."""

NoteRule: TypeAlias = Literal["milliseconds-as-text", "loose-time", "output-folder"]
"""What older files do that a program may not write any more."""


@dataclass(frozen=True)
class Chapter:
    """One part of the recording, in whole milliseconds from its start. `end_ms` is where the next one may begin."""

    name: str
    start_ms: int
    end_ms: int
    output_name: str | None = None


@dataclass(frozen=True)
class Output:
    """Where a program that cuts the recording puts the pieces."""

    folder: str | None = None
    naming_pattern: str | None = None


@dataclass(frozen=True)
class Encoder:
    crf: int | None = None
    cq: int | None = None
    preset: str | None = None
    threads: int | None = None


@dataclass(frozen=True)
class Note:
    """Something in a file that was read, but that a program may not write any more. `where` is like chapters[2].start."""

    rule: NoteRule
    where: str


@dataclass(frozen=True)
class ChapterFile:
    chapters: tuple[Chapter, ...]
    output: Output = field(default_factory=Output)
    encoder: Encoder = field(default_factory=Encoder)
    notes: tuple[Note, ...] = ()


class ChapterFileError(ValueError):
    """The file cannot be read. `where` is like chapters[2].start, or empty for the file as a whole."""

    def __init__(self, rule: ErrorRule, where: str, message: str) -> None:
        super().__init__(f"{where}: {message}" if where else message)
        self.rule: ErrorRule = rule
        self.where: str = where
