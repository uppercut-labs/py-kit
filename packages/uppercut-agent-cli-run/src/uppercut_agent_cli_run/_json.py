"""Reading decoded JSON whose shape another program decides."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence


def object_on_line(line: str) -> Mapping[str, object] | None:
    """The JSON object on one line, or None when the line holds anything else."""
    text: str = line.strip()
    if not text.startswith("{"):
        return None
    try:
        value: object = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def object_at(source: Mapping[str, object], key: str) -> Mapping[str, object]:
    """The object under `key`, or an empty one."""
    value: object = source.get(key)
    return value if isinstance(value, dict) else {}


def objects_at(source: Mapping[str, object], key: str) -> Sequence[Mapping[str, object]]:
    """The objects in the list under `key`."""
    value: object = source.get(key)
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def text_at(source: Mapping[str, object], key: str) -> str | None:
    """The string under `key`, or None when it is missing, empty or not a string."""
    value: object = source.get(key)
    return value if isinstance(value, str) and value else None


def count_at(source: Mapping[str, object], key: str) -> int:
    """The whole number under `key`, or 0."""
    value: object = source.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def number_at(source: Mapping[str, object], key: str) -> float | None:
    """The number under `key`, or None."""
    value: object = source.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
