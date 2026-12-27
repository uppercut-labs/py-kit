"""Asks xcresulttool for JSON, or reads JSON it wrote earlier, and checks the shape of what comes back."""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

TOOL: Final[tuple[str, ...]] = ("xcrun", "xcresulttool")


class InputError(ValueError):
    """A file is missing, or it is not what xcresulttool writes."""


class ToolError(RuntimeError):
    """xcresulttool, or another program of the Mac, is missing or failed."""


def run_tool(command: Sequence[str]) -> str:
    """What a program printed. Raises ToolError with the first line of its own message when it fails."""
    try:
        done: subprocess.CompletedProcess[str] = subprocess.run(list(command), capture_output=True, text=True, encoding="utf-8", check=False)
    except FileNotFoundError as error:
        raise ToolError(f"{command[0]} is not installed: this step needs a Mac with Xcode 16 or later") from error
    if done.returncode != 0:
        lines: list[str] = [line.strip() for line in (done.stderr + "\n" + done.stdout).splitlines() if line.strip()]
        raise ToolError(f"{' '.join(command[:4])} ended with {done.returncode}: {lines[0] if lines else 'no message'}")
    return done.stdout


def is_bundle(path: Path) -> bool:
    """Whether the path is a result bundle, and not JSON or attachments that were exported from one."""
    return path.is_dir() and (path / "Info.plist").is_file()


def test_results(path: Path, kind: str) -> object:
    """The JSON of `xcresulttool get test-results KIND`, from a bundle or from a file with that output."""
    if is_bundle(path):
        return parse_json(run_tool([*TOOL, "get", "test-results", kind, "--path", str(path), "--compact"]), f"xcresulttool's {kind}")
    if path.is_dir():
        raise InputError(f"{path} is not a result bundle: it has no Info.plist")
    return read_json(path)


def read_json(path: Path) -> object:
    """The JSON in a file, unchecked."""
    try:
        text: str = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"cannot read {path}: {error}") from error
    return parse_json(text, str(path))


def parse_json(text: str, source: str) -> object:
    """Decoded JSON, unchecked. `source` names it in the error."""
    try:
        value: object = json.loads(text)
    except ValueError as error:
        raise InputError(f"{source} is not JSON: {error}") from error
    return value


def as_object(value: object, where: str) -> Mapping[str, object]:
    """The value as a JSON object, or InputError."""
    if not isinstance(value, dict):
        raise InputError(f"{where} should be a JSON object")
    return value


def as_list(value: object, where: str) -> Sequence[object]:
    """The value as a JSON list, or InputError."""
    if not isinstance(value, list):
        raise InputError(f"{where} should be a JSON list")
    return value


def text_of(node: Mapping[str, object], key: str, where: str) -> str:
    """The text under a key that has to be there."""
    value: object = node.get(key)
    if not isinstance(value, str):
        raise InputError(f'{where} has no text "{key}"')
    return value


def number_of(value: object, where: str) -> float:
    """A finite number that is not negative. JSON as Python reads it also allows NaN and true."""
    number: float = measured(value, where)
    if number < 0:
        raise InputError(f"{where} should be a number that is not negative, not {value!r}")
    return number


def measured(value: object, where: str) -> float:
    """A finite number. It can be negative: the memory metric is a difference, and an app can give memory back."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InputError(f"{where} should be a number, not {value!r}")
    return float(value)
