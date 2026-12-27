"""Reading a chapter file."""

import json
import re
from collections.abc import Container, Iterable
from typing import Final, NoReturn

from uppercut_chapter_file.model import Chapter, ChapterFile, ChapterFileError, Encoder, Note, NoteRule, Output

LARGEST_MS: Final[int] = 2**53 - 1
"""No time past this: a program that keeps numbers as doubles could not hold it."""

_TIME: Final[re.Pattern[str]] = re.compile(r"(?:([0-9]+):)?([0-5]?[0-9]):([0-5][0-9])(?:\.([0-9]{1,3}))?")
# What the first readers also took: any count of digits, as long as minutes and seconds stay below 60.
_LOOSE_TIME: Final[re.Pattern[str]] = re.compile(r"(?:([0-9]+):)?([0-9]+):([0-9]+)(?:\.([0-9]{1,3}))?")
_DIGITS: Final[re.Pattern[str]] = re.compile(r"[0-9]+")
_HALF_CHARACTER: Final[re.Pattern[str]] = re.compile("[\ud800-\udfff]")
_DEEPEST: Final[int] = 64
"""Where the parsers of some languages stop. A chapter file is three deep."""
_SPACE: Final[str] = " \t\r\n\f\v"


def parse_chapter_file(text: str | bytes) -> ChapterFile:
    """Read a chapter file's JSON. Raises `ChapterFileError`.

    What only older files hold is read too, and named in `notes`. Whether the chapters fit each other and the
    recording is a question for `timeline_problems`.
    """
    try:
        document: object = json.loads(
            text.removeprefix("\ufeff") if isinstance(text, str) else text.decode("utf-8-sig"),
            parse_constant=_refuse_constant,
            parse_int=_json_integer,
        )
    except (ValueError, RecursionError) as error:
        raise ChapterFileError("not-json", "", f"not JSON: {error}") from error
    if not _is_plain_json(document, 1):
        raise ChapterFileError("not-json", "", "holds half a character such as \\ud83d, or is nested too deep")
    return read_chapters(document)


def read_chapters(document: object) -> ChapterFile:
    """The same for a value that is already parsed, for example by a YAML library."""
    notes: list[Note] = []
    root: dict[str, object] = _object(document, "", {"$schema", "version", "output", "encoder", "chapters"})
    if "$schema" in root and not isinstance(root["$schema"], str):
        raise ChapterFileError("wrong-type", "$schema", "must be text")
    if "version" in root and _whole(root["version"]) != 1:
        raise ChapterFileError("version", "version", "must be 1")
    output: dict[str, object] = _object(root.get("output", {}), "output", {"folder", "namingPattern"})
    folder: str | None = _optional_text(output, "folder", "output.folder")
    naming_pattern: str | None = _optional_text(output, "namingPattern", "output.namingPattern")
    if folder is not None and not is_folder_name(folder):
        notes.append(Note("output-folder", "output.folder"))
    if "chapters" not in root:
        raise ChapterFileError("missing-field", "chapters", "is required")
    entries: object = root["chapters"]
    if not isinstance(entries, list):
        raise ChapterFileError("wrong-type", "chapters", "must be a list")
    if not entries:
        raise ChapterFileError("no-chapters", "chapters", "must hold at least one chapter")
    return ChapterFile(
        chapters=tuple(_chapter(entry, f"chapters[{index}]", notes) for index, entry in enumerate(entries)),
        output=Output(folder, naming_pattern),
        encoder=_encoder(root.get("encoder", {})),
        notes=tuple(notes),
    )


def parse_time(value: object) -> tuple[int, NoteRule | None]:
    """A time in milliseconds, and the note it deserves when only older files write it so. Raises `ValueError`."""
    number: int | None = _whole(value)
    if number is not None:
        return _within_reach(number), None
    if not isinstance(value, str):
        raise ValueError(f"not a time: {value!r}")
    text: str = value.strip(_SPACE)
    if _DIGITS.fullmatch(text):
        return _within_reach(_number(text)), "milliseconds-as-text"
    match: re.Match[str] | None = _LOOSE_TIME.fullmatch(text)
    if match is None:
        raise ValueError(f"not a time like 1:02:03.500: {value!r}")
    hours, minutes, seconds = (_number(part or "0") for part in match.group(1, 2, 3))
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"minutes and seconds stop at 59: {value!r}")
    fraction: int = int((match[4] or "0").ljust(3, "0"))
    is_strict: bool = text == value and _TIME.fullmatch(text) is not None
    total: int = ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction
    return _within_reach(total), None if is_strict else "loose-time"


def is_folder_name(folder: str) -> bool:
    """One folder beside the recording: no path, no drive and not the folder itself."""
    name: str = folder.strip(_SPACE)
    return name not in {".", ".."} and not re.search(r"[/\\]|^[A-Za-z]:", name)


def _chapter(value: object, where: str, notes: list[Note]) -> Chapter:
    fields: dict[str, object] = _object(value, where, {"name", "start", "end", "outputName"})
    for name in ("name", "start", "end"):
        if name not in fields:
            raise ChapterFileError("missing-field", f"{where}.{name}", "is required")
    times: list[int] = []
    for name in ("start", "end"):
        try:
            time_ms, note = parse_time(fields[name])
        except ValueError as error:
            raise ChapterFileError("time", f"{where}.{name}", str(error)) from error
        times.append(time_ms)
        if note is not None:
            notes.append(Note(note, f"{where}.{name}"))
    if times[1] <= times[0]:
        raise ChapterFileError("end-before-start", where, "must end after it starts")
    return Chapter(
        name=_text(fields["name"], f"{where}.name"),
        start_ms=times[0],
        end_ms=times[1],
        output_name=_optional_text(fields, "outputName", f"{where}.outputName"),
    )


def _encoder(value: object) -> Encoder:
    fields: dict[str, object] = _object(value, "encoder", {"crf", "cq", "preset", "threads"})
    return Encoder(
        crf=_optional_number(fields, "crf", 51),
        cq=_optional_number(fields, "cq", 51),
        preset=_optional_text(fields, "preset", "encoder.preset"),
        threads=_optional_number(fields, "threads", 255),
    )


def _optional_number(fields: dict[str, object], name: str, largest: int) -> int | None:
    if name not in fields:
        return None
    number: int | None = _whole(fields[name])
    if number is None:
        raise ChapterFileError("wrong-type", f"encoder.{name}", "must be a whole number")
    if not 0 <= number <= largest:
        raise ChapterFileError("out-of-range", f"encoder.{name}", f"goes from 0 to {largest}")
    return number


def _object(value: object, where: str, known: Container[str]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ChapterFileError("wrong-type" if where else "not-an-object", where, "must be an object")
    for name in value:
        if name not in known:
            raise ChapterFileError("unknown-field", f"{where}.{name}".removeprefix("."), "is not a field of this file")
    return value


def _optional_text(fields: dict[str, object], name: str, where: str) -> str | None:
    return _text(fields[name], where) if name in fields else None


def _text(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise ChapterFileError("wrong-type", where, "must be text")
    if value.strip(_SPACE) == "":
        raise ChapterFileError("blank", where, "must not be blank")
    if _HALF_CHARACTER.search(value):
        raise ChapterFileError("not-json", where, "holds half a character")
    return value


def _whole(value: object) -> int | None:
    # True is an int in Python, and 5.0 is not written as a whole number.
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(digits: str) -> int:
    """However many zeros it begins with. Twenty digits are past every limit here, and `int` stops at 4,300."""
    return int(digits.lstrip("0")[:20] or "0")


def _json_integer(text: str) -> int:
    return -_number(text[1:]) if text.startswith("-") else _number(text)


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def _is_plain_json(value: object, depth: int) -> bool:
    """Whether a reader in another language can take it: no half of a surrogate pair, and nothing nested too deep."""
    if isinstance(value, str):
        return _HALF_CHARACTER.search(value) is None
    if not isinstance(value, (dict, list)):
        return True
    items: Iterable[object] = [*value.keys(), *value.values()] if isinstance(value, dict) else value
    return depth <= _DEEPEST and all(_is_plain_json(item, depth + 1) for item in items)


def _within_reach(time_ms: int) -> int:
    if not 0 <= time_ms <= LARGEST_MS:
        _refuse_reach(time_ms)
    return time_ms


def _refuse_reach(time_ms: int) -> NoReturn:
    raise ValueError(f"no recording has a time of {time_ms} ms")
