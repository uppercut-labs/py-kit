"""The gate file of a repository: its steps, and the branches a failure protects."""

from __future__ import annotations

import fnmatch
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, TypeAlias

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

GATE_FILE: Final[str] = "gate.toml"
DEFAULT_TIMEOUT_SECONDS: Final[int] = 3600

Table: TypeAlias = Mapping[str, object]


class ConfigError(Exception):
    """The gate file cannot be used."""


@dataclass(frozen=True)
class Step:
    """One check."""

    name: str
    command: tuple[str, ...]
    if_exists: str | None
    if_changed: tuple[str, ...]
    timeout_seconds: int


@dataclass(frozen=True)
class Gate:
    """A whole gate file."""

    steps: tuple[Step, ...]
    protect: tuple[str, ...]
    share: tuple[str, ...]

    def protects(self, branch: str) -> bool:
        """Whether a failure stops a push to this branch, rather than only warn."""
        return any(fnmatch.fnmatchcase(branch, pattern) for pattern in self.protect)


def _only(table: Table, where: str, *known: str) -> None:
    unknown: list[str] = sorted(set(table) - set(known))
    if unknown:
        raise ConfigError(f"{where} has a key this tool does not know: {', '.join(unknown)}")


def _texts(table: Table, key: str, where: str) -> tuple[str, ...]:
    value: object = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{key} in {where} must be a list of texts")
    return tuple(value)


def _text(table: Table, key: str, where: str) -> str:
    value: object = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} needs {key}, a text that is not empty")
    return value


def _step(value: object, number: int) -> Step:
    where: str = f"[[step]] number {number}"
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table")
    _only(value, where, "name", "run", "if_exists", "if_changed", "timeout_seconds")
    timeout: object = value.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ConfigError(f"timeout_seconds in {where} must be a whole number above 0")
    try:
        command: list[str] = shlex.split(_text(value, "run", where))
    except ValueError as error:
        raise ConfigError(f"run in {where} cannot be read: {error}") from error
    return Step(
        name=_text(value, "name", where),
        command=tuple(command),
        if_exists=_text(value, "if_exists", where) if "if_exists" in value else None,
        if_changed=_texts(value, "if_changed", where),
        timeout_seconds=timeout,
    )


def parse_gate(text: str) -> Gate:
    """Read a gate file, or raise ConfigError with what is wrong in it."""
    try:
        table: dict[str, object] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"it is not valid TOML: {error}") from error
    _only(table, "the file", "step", "protect", "share")
    steps: object = table.get("step", [])
    if not isinstance(steps, list) or not steps:
        raise ConfigError("it has no [[step]], so it would check nothing")
    share: tuple[str, ...] = _texts(table, "share", "the file")
    for path in share:
        if path.startswith(("/", "~")) or ".." in path.split("/"):
            raise ConfigError(f"{path} in share must be a path inside the repository")
    return Gate(
        steps=tuple(_step(value, number) for number, value in enumerate(steps, 1)),
        # With no word on it, every branch is protected: a gate that only warns has to be asked for.
        protect=_texts(table, "protect", "the file") if "protect" in table else ("*",),
        share=tuple(path.rstrip("/") for path in share),
    )
