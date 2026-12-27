"""Reading decoded JSON whose shape another program decides."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone


def object_on_line(line: bytes) -> Mapping[str, object] | None:
    """The JSON object on one line, or None when the line holds anything else."""
    text: bytes = line.strip()
    if not text.startswith(b"{"):
        return None
    try:
        value: object = json.loads(text)
    except (ValueError, RecursionError):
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


def content_text(content: object) -> str:
    """The text of a message or tool result, which is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        inner: object = content.get("text") or content.get("content")
        return inner if isinstance(inner, str) else json.dumps(content)
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(str(block["text"]))
    return "\n".join(parts)


def moment_at(source: Mapping[str, object], key: str) -> datetime | None:
    """The ISO timestamp under `key`, with its zone, or None."""
    text: str | None = text_at(source, key)
    if text is None:
        return None
    # Python 3.10 reads no Z, and only three or six decimals. Go drops the zeros at the end, so any number can come.
    plain: str = re.sub(r"\.(\d+)", lambda found: f".{found.group(1)[:6]:0<6}", text.replace("Z", "+00:00"))
    try:
        found: datetime = datetime.fromisoformat(plain)
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)
