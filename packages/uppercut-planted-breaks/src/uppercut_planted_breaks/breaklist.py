"""The list of breaks: what a planted-breaks.toml (or .json) may say, and applying one edit."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, Literal, TypeAlias, cast

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from uppercut_planted_breaks.scratch import leads_outside

SystemName: TypeAlias = Literal["linux", "macos", "windows"]

SYSTEMS: Final[tuple[SystemName, ...]] = ("linux", "macos", "windows")
DEFAULT_TIMEOUT_SECONDS: Final[float] = 600.0
LIST_KEYS: Final[frozenset[str]] = frozenset({"root", "link", "copy", "setup", "check", "env", "timeout", "break"})
BREAK_KEYS: Final[frozenset[str]] = frozenset({"name", "expect", "edit", "setup", "check", "env", "timeout", "on"})
EDIT_KEYS: Final[frozenset[str]] = frozenset({"file", "old", "new", "every", "create", "delete"})


class ListError(Exception):
    """The list cannot be used as written. The message names the entry and the fix."""


class StaleEditError(Exception):
    """An edit no longer applies to the project, so its break would break nothing."""


@dataclass(frozen=True)
class Replace:
    file: str
    old: str
    new: str
    every: bool


@dataclass(frozen=True)
class Create:
    file: str
    text: str


@dataclass(frozen=True)
class Delete:
    file: str


Edit: TypeAlias = Replace | Create | Delete


@dataclass(frozen=True)
class Check:
    """What is run for a break. Breaks that share one also share its run on the clean copy."""

    setup: tuple[tuple[str, ...], ...]
    command: tuple[str, ...]
    env: tuple[tuple[str, str], ...]
    timeout_seconds: float


@dataclass(frozen=True)
class Break:
    name: str
    expect: re.Pattern[str]
    edits: tuple[Edit, ...]
    check: Check
    systems: tuple[SystemName, ...]


@dataclass(frozen=True)
class BreakList:
    # Where edits and commands are relative to. The scratch copy holds the whole Git repository around it.
    root: Path
    link: tuple[str, ...]
    copy: tuple[str, ...]
    breaks: tuple[Break, ...]


def read_break_list(path: Path) -> BreakList:
    """Reads and checks a list, or raises ListError."""
    try:
        text: str = path.read_text(encoding="utf-8")
        data: object = json.loads(text) if path.suffix == ".json" else tomllib.loads(text)
    except FileNotFoundError as error:
        raise ListError(f"{path}: no such file") from error
    except (ValueError, OSError) as error:
        raise ListError(f"{path}: {error}") from error
    table: Mapping[str, object] = _table(data, str(path), LIST_KEYS)
    entries: object = table.get("break", [])
    if not isinstance(entries, list) or not entries:
        raise ListError(f"{path}: no [[break]] in it, so there is nothing to prove")
    root: Path = (path.parent / _text(table, "root", str(path), ".")).resolve()
    if not root.is_dir():
        raise ListError(f"{path}: root {root} is not a folder")
    breaks: tuple[Break, ...] = tuple(
        _read_break(entry, table, f"{path}: break {index}") for index, entry in enumerate(entries, 1)
    )
    names: list[str] = [planted.name for planted in breaks]
    repeated: list[str] = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ListError(f"{path}: two breaks are called {', '.join(repeated)}")
    link: tuple[str, ...] = _inside_paths(table, "link", str(path))
    for planted in breaks:
        for edit in planted.edits:
            if any(PurePosixPath(edit.file).is_relative_to(folder) for folder in link):
                raise ListError(f"{path}: {planted.name}: {edit.file} is in a linked folder; put it under copy")
    return BreakList(
        root=root,
        link=link,
        copy=_inside_paths(table, "copy", str(path)),
        breaks=breaks,
    )


def apply_edit(folder: Path, edit: Edit) -> None:
    """Makes one edit under folder, or raises StaleEditError when there is nothing there to break."""
    path: Path = folder / edit.file
    if leads_outside(folder, edit.file):
        # A linked folder or a link in the project leads to a real file. The break must never reach it.
        raise StaleEditError(f"{edit.file} is a link to a file outside the scratch copy; break that file itself")
    match edit:
        case Create(text=text):
            if path.exists():
                raise StaleEditError(f"{edit.file} exists already, so creating it breaks nothing")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
        case Delete():
            if not path.is_file():
                raise StaleEditError(f"{edit.file} is not there to delete")
            path.unlink()
        case Replace():
            if not path.is_file():
                raise StaleEditError(f"{edit.file} is gone")
            path.write_bytes(_replaced(path.read_bytes(), edit))
        case _:
            raise AssertionError(f"unexpected {edit!r}")


def _replaced(content: bytes, edit: Replace) -> bytes:
    # The list is written with LF. A Windows checkout can hold CRLF, and the break must still apply there.
    line_end: bytes = b"\r\n" if b"\r\n" in content else b"\n"
    old: bytes = edit.old.encode("utf-8").replace(b"\n", line_end)
    new: bytes = edit.new.encode("utf-8").replace(b"\n", line_end)
    count: int = content.count(old)
    if count == 0:
        raise StaleEditError(f"{edit.file} no longer holds the text this break replaces")
    if count > 1 and not edit.every:
        raise StaleEditError(f"{edit.file} holds the text {count} times; give more of it, or set every = true")
    return content.replace(old, new)


def _read_break(entry: object, defaults: Mapping[str, object], where: str) -> Break:
    table: Mapping[str, object] = _table(entry, where, BREAK_KEYS)
    name: str = _text(table, "name", where)
    named: str = f"{where} ({name})"
    expect: str = _text(table, "expect", named)
    try:
        pattern: re.Pattern[str] = re.compile(expect, re.MULTILINE)
    except re.error as error:
        raise ListError(f"{named}: expect is not a regular expression: {error}") from error
    if pattern.search(""):
        raise ListError(f"{named}: expect matches empty text, so any failure would do")
    edits: object = table.get("edit", [])
    if not isinstance(edits, list) or not edits:
        raise ListError(f"{named}: no [[break.edit]], so nothing would be broken")
    systems: tuple[str, ...] = _texts(table, "on", named)
    unknown: list[str] = sorted(set(systems) - set(SYSTEMS))
    if unknown:
        raise ListError(f"{named}: on takes {', '.join(SYSTEMS)}, not {', '.join(unknown)}")
    return Break(
        name=name,
        expect=pattern,
        edits=tuple(_read_edit(edit, named) for edit in edits),
        check=_read_check({**defaults, **table}, named),
        systems=cast("tuple[SystemName, ...]", systems) or SYSTEMS,
    )


def _read_check(table: Mapping[str, object], where: str) -> Check:
    command: tuple[str, ...] = _texts(table, "check", where)
    if not command:
        raise ListError(f"{where}: no check, here or at the top of the list")
    setup: object = table.get("setup", [])
    if not isinstance(setup, list) or not all(isinstance(step, list) and step for step in setup):
        raise ListError(f'{where}: setup must be a list of commands, such as [["npm", "run", "build"]]')
    env: object = table.get("env", {})
    if not isinstance(env, dict) or not all(isinstance(value, str) for value in env.values()):
        raise ListError(f"{where}: env must be a table of texts")
    timeout: object = table.get("timeout", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ListError(f"{where}: timeout must be a number of seconds above 0")
    return Check(
        setup=tuple(_texts({"setup": step}, "setup", where) for step in setup),
        command=command,
        env=tuple(sorted(env.items())),
        timeout_seconds=float(timeout),
    )


def _read_edit(entry: object, where: str) -> Edit:
    table: Mapping[str, object] = _table(entry, where, EDIT_KEYS)
    file: str = _inside(_text(table, "file", where), where)
    shape: frozenset[str] = frozenset(table) - {"file", "every"}
    if shape == {"create"}:
        return Create(file, _text(table, "create", where, empty=True))
    if shape == {"delete"} and table["delete"] is True:
        return Delete(file)
    if shape != {"old", "new"}:
        raise ListError(f"{where}: an edit of {file} needs old and new, or create, or delete = true")
    every: object = table.get("every", False)
    if not isinstance(every, bool):
        raise ListError(f"{where}: every must be true or false")
    old: str = _text(table, "old", where)
    new: str = _text(table, "new", where, empty=True)
    if old == new:
        raise ListError(f"{where}: old and new are the same in {file}")
    return Replace(file, old, new, every)


def _table(value: object, where: str, known: frozenset[str]) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ListError(f"{where}: must be a table")
    unknown: list[str] = sorted(str(key) for key in value if key not in known)
    if unknown:
        raise ListError(f"{where}: unknown key {', '.join(unknown)}")
    return value


def _text(table: Mapping[str, object], key: str, where: str, default: str | None = None, *, empty: bool = False) -> str:
    value: object = table.get(key, default)
    if not isinstance(value, str) or (not value and not empty):
        raise ListError(f"{where}: {key} must be a text")
    return value


def _texts(table: Mapping[str, object], key: str, where: str) -> tuple[str, ...]:
    value: object = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ListError(f"{where}: {key} must be a list of texts")
    return tuple(value)


def _inside_paths(table: Mapping[str, object], key: str, where: str) -> tuple[str, ...]:
    return tuple(_inside(item, where) for item in _texts(table, key, where))


def _inside(file: str, where: str) -> str:
    """The path as given, or a ListError: a path that leaves the copy would edit something real."""
    path: PurePosixPath = PurePosixPath(file.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or ":" in path.parts[0]:
        raise ListError(f"{where}: {file} must be a path inside the project")
    return file
