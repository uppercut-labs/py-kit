"""The export's settings file: what is public, what is internal, and how the public commit is made."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, TypeAlias

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

CONFIG_NAME: Final[str] = "public-tree.toml"
WILDCARD: Final[re.Pattern[str]] = re.compile(r"[*?\[]")


class ConfigError(Exception):
    """The settings file cannot be used."""


@dataclass(frozen=True)
class Entry:
    """One line of the public or the internal list."""

    path: str
    public: bool

    @property
    def is_glob(self) -> bool:
        """Whether the entry has a wildcard. `*` matches `/` too."""
        return WILDCARD.search(self.path) is not None


@dataclass(frozen=True)
class Replacement:
    """A change to the text of public files."""

    find: re.Pattern[str]
    text: str
    files: str


@dataclass(frozen=True)
class CommitSettings:
    """Who makes the public commit, and its message."""

    name: str
    email: str
    message: str


@dataclass(frozen=True)
class ScanSettings:
    """What publish-scan looks for in the public copy. `words` is None when the file turned the word list off."""

    presets: tuple[str, ...]
    words: str | None
    no_words: bool
    values_from: tuple[str, ...]
    public_values: tuple[str, ...]
    allow_emails: tuple[str, ...]
    allow: str | None
    gitleaks: bool


@dataclass(frozen=True)
class Config:
    """A whole settings file."""

    entries: tuple[Entry, ...]
    overlay: str | None
    replacements: tuple[Replacement, ...]
    checks: tuple[str, ...]
    commit: CommitSettings | None
    scan: ScanSettings


Table: TypeAlias = Mapping[str, object]


def _only(table: Table, where: str, *known: str) -> None:
    unknown: list[str] = sorted(set(table) - set(known))
    if unknown:
        raise ConfigError(f"{where} has a key this tool does not know: {', '.join(unknown)}")


def _text(table: Table, key: str, where: str) -> str:
    value: object = table.get(key)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where} needs {key}, a text that is not empty")
    return value


def _texts(table: Table, key: str, where: str) -> tuple[str, ...]:
    value: object = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{key} in {where} must be a list of texts")
    return tuple(value)


def _table(table: Table, key: str) -> Table:
    value: object = table.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a table")
    return value


def _entries(table: Table) -> tuple[Entry, ...]:
    entries: list[Entry] = [
        *(Entry(path, True) for path in _texts(table, "public", "the file")),
        *(Entry(path, False) for path in _texts(table, "internal", "the file")),
    ]
    if not any(entry.public for entry in entries):
        raise ConfigError("the public list is empty")
    seen: set[str] = set()
    for entry in entries:
        parts: list[str] = entry.path.split("/")
        if entry.path.startswith("/") or "\\" in entry.path or "." in parts or ".." in parts:
            raise ConfigError(f"{entry.path} must be a path from the top of the repository, with /")
        if entry.path in seen:
            raise ConfigError(f"{entry.path} is listed twice")
        seen.add(entry.path)
    return tuple(entries)


def _replacement(value: object, number: int) -> Replacement:
    where: str = f"[[replace]] number {number}"
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table")
    _only(value, where, "find", "with", "files")
    text: object = value.get("with")
    if not isinstance(text, str):
        raise ConfigError(f"{where} needs with, the text to put there")
    try:
        find: re.Pattern[str] = re.compile(_text(value, "find", where), re.MULTILINE)
    except re.error as error:
        raise ConfigError(f"{where}: find is not a valid regular expression ({error.msg})") from error
    return Replacement(find, text, _text(value, "files", where) if "files" in value else "*")


def _commit(table: Table) -> CommitSettings:
    _only(table, "[commit]", "name", "email", "message")
    settings: CommitSettings = CommitSettings(*(_text(table, key, "[commit]") for key in ("name", "email", "message")))
    if re.search(r"[<>\n]", settings.name + settings.email) or "@" not in settings.email:
        raise ConfigError("[commit] needs a plain name and an email address")
    return settings


def _scan(table: Table) -> ScanSettings:
    _only(table, "[scan]", "presets", "words", "values_from", "public_values", "allow_emails", "allow", "gitleaks")
    words: object = table.get("words")
    if words is not None and words is not False and not (isinstance(words, str) and words):
        raise ConfigError("words in [scan] must be a file, or false when there is no word list")
    gitleaks: object = table.get("gitleaks", False)
    if not isinstance(gitleaks, bool):
        raise ConfigError("gitleaks in [scan] must be true or false")
    return ScanSettings(
        presets=_texts(table, "presets", "[scan]") if "presets" in table else ("public-tree",),
        words=words if isinstance(words, str) else None,
        no_words=words is False,
        values_from=_texts(table, "values_from", "[scan]"),
        public_values=_texts(table, "public_values", "[scan]"),
        allow_emails=_texts(table, "allow_emails", "[scan]"),
        allow=_text(table, "allow", "[scan]") if "allow" in table else None,
        gitleaks=gitleaks,
    )


def parse_config(text: str) -> Config:
    """Read a settings file, or raise ConfigError with what is wrong in it."""
    try:
        table: dict[str, object] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"it is not valid TOML: {error}") from error
    _only(table, "the file", "public", "internal", "overlay", "replace", "checks", "commit", "scan")
    replacements: object = table.get("replace", [])
    if not isinstance(replacements, list):
        raise ConfigError("write replacements as [[replace]] tables")
    return Config(
        entries=_entries(table),
        overlay=_text(table, "overlay", "the file").strip("/") if "overlay" in table else None,
        replacements=tuple(_replacement(value, number) for number, value in enumerate(replacements, 1)),
        checks=_texts(table, "checks", "the file"),
        commit=_commit(_table(table, "commit")) if "commit" in table else None,
        scan=_scan(_table(table, "scan")),
    )
