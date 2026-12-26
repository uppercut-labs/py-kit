from __future__ import annotations

import difflib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from uppercut_revisioned_file import write_bytes

from ._lock import one_at_a_time


class ReplaceError(Exception):
    """An edit could not be applied. No file was changed."""


@dataclass(frozen=True)
class Edit:
    """Replace ``old`` with ``new`` in ``path``. ``old`` must occur exactly ``count`` times.

    With ``drop_lines``, a match that covers whole lines takes the line ending after it along.
    """

    path: str
    old: str
    new: str
    count: int = 1
    drop_lines: bool = False


def replace_in(data: bytes, edit: Edit) -> bytes:
    """Return ``data`` with the edit applied, or raise ``ReplaceError`` if the count is wrong.

    A line break in ``old`` matches LF and CRLF. Line breaks in ``new`` take the ending of the text they
    replace, or the file's most common ending.
    """
    old = edit.old.replace("\r\n", "\n").encode()
    new = edit.new.replace("\r\n", "\n").encode()
    if not old:
        raise ReplaceError(f"{edit.path}: the old text is empty")
    if edit.count < 1:
        raise ReplaceError(f"{edit.path}: the count must be 1 or more")
    # The lookbehind keeps a match that starts with a line break from splitting a CRLF pair.
    pattern = re.escape(old).replace(b"\\\n", b"\n").replace(b"\n", b"(?:\r\n|(?<!\r)\n)")
    matches = list(re.finditer(pattern, data))
    if len(matches) != edit.count:
        raise ReplaceError(_wrong_count(data, edit, len(matches)))
    crlf = data.count(b"\r\n")
    file_ending = b"\r\n" if crlf > data.count(b"\n") - crlf else b"\n"
    parts, at = [], 0
    for match in matches:
        found, end = match.group(0), match.end()
        ending = file_ending
        if b"\n" in found:
            ending = b"\r\n" if b"\r\n" in found else b"\n"
        if edit.drop_lines and match.start() in (0, data.rfind(b"\n", 0, match.start()) + 1):
            line_break = re.compile(b"\r?\n").match(data, end)
            end = line_break.end() if line_break else end
        parts += [data[at : match.start()], new.replace(b"\n", ending)]
        at = end
    return b"".join([*parts, data[at:]])


def plan_edits(edits: Iterable[Edit]) -> dict[Path, tuple[bytes, bytes]]:
    """Work out every edit in memory, in order, and return ``{path: (before, after)}``. Writes nothing."""
    plan: dict[Path, tuple[bytes, bytes]] = {}
    # One file can have several names: a link, or another letter case on macOS and Windows.
    names: dict[tuple[int, int], Path] = {}
    for number, edit in enumerate(edits, 1):
        try:
            path = Path(edit.path).resolve()
            identity = path.stat()
            path = names.setdefault((identity.st_dev, identity.st_ino), path)
            if path not in plan:
                data = path.read_bytes()
                plan[path] = (data, data)
        except OSError as error:
            raise ReplaceError(f"edit {number}: {edit.path}: {error.strerror or error}") from error
        before, current = plan[path]
        try:
            plan[path] = (before, replace_in(current, edit))
        except ReplaceError as error:
            raise ReplaceError(f"edit {number}: {error}") from None
    if not plan:
        raise ReplaceError("there are no edits")
    return plan


def apply_edits(edits: Iterable[Edit]) -> list[Path]:
    """Apply every edit, or none if any would fail to match. Returns the files whose content changed."""
    edits = list(edits)
    with one_at_a_time():
        changed = [(path, after) for path, (before, after) in plan_edits(edits).items() if after != before]
        for path, after in changed:
            write_bytes(path, after)
    return [path for path, _ in changed]


def _wrong_count(data: bytes, edit: Edit, found: int) -> str:
    wanted = "once" if edit.count == 1 else f"{edit.count} times"
    if found:
        return f"{edit.path}: the old text occurs {found} times, expected {wanted}"
    message = f"{edit.path}: the old text was not found"
    first = next((line.strip() for line in edit.old.splitlines() if line.strip()), "")
    lines = data.decode("utf-8", "replace").splitlines()
    close = difflib.get_close_matches(first, {line.strip() for line in lines}, n=1, cutoff=0.6)
    if not close:
        return message
    number = next(n for n, line in enumerate(lines, 1) if line.strip() == close[0])
    if close[0] == first:
        return f"{message}. Its first line is line {number}, so the difference is in spacing or a later line"
    return f"{message}. The closest line is {number}: {close[0][:160]}"
