from __future__ import annotations

import re

from ._replace import Edit, ReplaceError

_OLD = re.compile(r"<<<<<<< OLD(?: x(\d+))?\s*")
_NEW = "======= NEW"
_END = ">>>>>>> END"
_FILE = re.compile(r"\*\*\* FILE (.+?)\s*")


def parse_script(text: str, path: str | None = None) -> list[Edit]:
    """Read edits written as blocks. ``path`` is the file for blocks before any ``*** FILE`` line."""
    edits: list[Edit] = []
    lines = text.replace("\r\n", "\n").split("\n")
    at = 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if not line.strip():
            continue
        if match := _FILE.fullmatch(line):
            path = match[1]
        elif match := _OLD.fullmatch(line):
            if path is None:
                raise ReplaceError(f"line {at}: no file is named for this edit")
            start = at
            old, at = _until(lines, at, _NEW, start)
            new, at = _until(lines, at, _END, start)
            edits.append(Edit(path, "\n".join(old), "\n".join(new), int(match[1] or 1), drop_lines=not new))
        else:
            raise ReplaceError(f"line {at}: expected '<<<<<<< OLD' or '*** FILE <path>', got: {line[:80]}")
    return edits


def _until(lines: list[str], at: int, marker: str, start: int) -> tuple[list[str], int]:
    for end in range(at, len(lines)):
        line = lines[end].rstrip()
        if line == marker:
            return lines[at:end], end + 1
        if line in (_NEW, _END) or _OLD.fullmatch(line):
            raise ReplaceError(f"line {end + 1}: found '{line}' where the edit on line {start} needs '{marker}'")
    raise ReplaceError(f"the edit that starts on line {start} has no '{marker}' line")
