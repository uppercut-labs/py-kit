"""chapter-file: check a chapter file, or turn chapters from one form into another."""

import argparse
import json
import sys
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from io import TextIOWrapper
from pathlib import Path

from uppercut_chapter_file.convert import chapters_from_media, chapters_from_text, chapters_to_text, text_problems
from uppercut_chapter_file.model import Chapter, ChapterFile, ChapterFileError
from uppercut_chapter_file.reader import parse_chapter_file
from uppercut_chapter_file.timeline import timeline_problems
from uppercut_chapter_file.writer import format_chapter_file


def main(argv: Sequence[str] | None = None) -> int:
    parser: argparse.ArgumentParser = _parser()
    options: argparse.Namespace = parser.parse_args(argv)
    # A file name the terminal cannot show must not end the check half way.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper) and stream.errors == "strict":
            stream.reconfigure(errors="backslashreplace")
    try:
        if options.action == "check":
            return _check(options.files, options.duration, options.youtube)
        return _convert(options.file, options.to, options.duration)
    except OSError as error:
        print(f"chapter-file: {error}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="chapter-file",
        description="Check chapter files, and convert chapters.",
        epilog="Exit codes: 0 all good, 1 a file is wrong or cannot be converted, 2 wrong usage or no such file.",
    )
    actions: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="action", required=True)
    check: argparse.ArgumentParser = actions.add_parser("check", help="say whether files keep the rule")
    check.add_argument("files", nargs="+", type=Path, metavar="FILE")
    check.add_argument("--duration", type=_duration_ms, metavar="SECONDS", help="how long the recording is")
    check.add_argument("--youtube", action="store_true", help="also hold the chapters against YouTube's rules")
    convert: argparse.ArgumentParser = actions.add_parser(
        "convert", help="read a chapter file, YouTube text, or ffprobe or yt-dlp JSON, and print another form"
    )
    convert.add_argument("file", type=Path, metavar="FILE", help="- for stdin")
    convert.add_argument("--to", choices=("file", "youtube"), default="file")
    convert.add_argument("--duration", type=_duration_ms, metavar="SECONDS", help="needed when the input has no ends")
    return parser


def _duration_ms(text: str) -> int:
    try:
        seconds: Decimal = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"{text} is not a number of seconds") from None
    if not seconds.is_finite() or not 0 < seconds < 10**9:
        raise argparse.ArgumentTypeError(f"{text} is not a number of seconds")
    return int(seconds * 1000)


def _check(files: Sequence[Path], duration_ms: int | None, is_for_youtube: bool) -> int:
    has_problem: bool = False
    for path in files:
        problems: list[str] = _file_problems(path.read_bytes(), duration_ms, is_for_youtube)
        for problem in problems:
            print(f"{path}: {problem}")
        if not problems:
            print(f"{path}: ok")
        has_problem = has_problem or bool(problems)
    return 1 if has_problem else 0


def _file_problems(content: bytes, duration_ms: int | None, is_for_youtube: bool) -> list[str]:
    try:
        file: ChapterFile = parse_chapter_file(content)
    except ChapterFileError as error:
        return [f"{error.rule}: {error}"]
    problems: list[str] = [f"older form: {note.rule}: {note.where}" for note in file.notes]
    problems += [f"{problem.rule}: {problem}" for problem in timeline_problems(file.chapters, duration_ms)]
    if is_for_youtube:
        problems += [f"youtube: {problem}" for problem in text_problems(file.chapters)]
    return problems


def _convert(path: Path, form: str, duration_ms: int | None) -> int:
    content: bytes = sys.stdin.buffer.read() if str(path) == "-" else path.read_bytes()
    try:
        file: ChapterFile = _read_any(content.decode("utf-8-sig"), duration_ms)
        text: str = format_chapter_file(file) if form == "file" else chapters_to_text(file.chapters)
    except ValueError as error:
        print(f"chapter-file: {path}: {error}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(text.encode())
    return 0


def _read_any(text: str, duration_ms: int | None) -> ChapterFile:
    try:
        document: object = json.loads(text)
    except RecursionError as error:
        raise ValueError("not JSON of chapters: nested too deep") from error
    except ValueError as error:
        if text.lstrip().startswith("{"):
            raise ValueError(f"not JSON: {error}") from error
        if duration_ms is None:
            raise ValueError("this text has no ends; say how long the recording is with --duration") from None
        return ChapterFile(tuple(chapters_from_text(text, duration_ms)))
    entries: object = document.get("chapters") if isinstance(document, dict) else None
    if isinstance(entries, list) and any(isinstance(entry, dict) and "start_time" in entry for entry in entries):
        chapters: list[Chapter] = chapters_from_media(document, duration_ms)
        return ChapterFile(tuple(chapters))
    if isinstance(document, dict) and "chapters" in document and entries is None:
        raise ValueError("no chapters in there")
    return parse_chapter_file(text)


if __name__ == "__main__":
    sys.exit(main())
