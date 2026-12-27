"""Scripts and lists of accepted spellings on disk."""

from __future__ import annotations

import json
from pathlib import Path

from .compare import ScriptLine
from .levels import SpeechCheckError


def read_script(path: Path) -> tuple[ScriptLine, ...]:
    """The lines of a script.

    A text file has one line for each part you would record again on its own. A `.json` file holds a list of texts or of
    objects with `text` and an `id` (or `i`), on its own or under `sentences`.
    """
    text: str = _read(path)
    if path.suffix.lower() != ".json":
        spoken: list[str] = [line.strip() for line in text.splitlines()]
        return tuple(ScriptLine(str(number), line) for number, line in enumerate(spoken, 1) if line)
    value: object = _decode(path, text)
    entries: object = value.get("sentences") if isinstance(value, dict) else value
    if not isinstance(entries, list):
        raise SpeechCheckError(f"{path}: expected a list of lines, or one under 'sentences'")
    lines: list[ScriptLine] = []
    for number, entry in enumerate(entries, 1):
        spoken_text: object = entry.get("text") if isinstance(entry, dict) else entry
        name: object = entry.get("id", entry.get("i", number)) if isinstance(entry, dict) else number
        if not isinstance(spoken_text, str):
            raise SpeechCheckError(f"{path}: line {number} has no text")
        lines.append(ScriptLine(str(name), spoken_text))
    return tuple(lines)


def read_same_as(path: Path) -> dict[str, str]:
    """Phrases that count as another phrase, from a JSON file.

    Either `{"heard": "meant"}`, or a glossary: `{"terms": [{"canonical": "meant", "variants": ["heard"]}]}`.
    """
    value: object = _decode(path, _read(path))
    if not isinstance(value, dict):
        raise SpeechCheckError(f"{path}: expected an object")
    if "terms" not in value:
        if not all(isinstance(meant, str) for meant in value.values()):
            raise SpeechCheckError(f"{path}: every value must be a phrase")
        return {str(said): str(meant) for said, meant in value.items()}
    same_as: dict[str, str] = {}
    terms: object = value["terms"]
    for number, term in enumerate(terms if isinstance(terms, list) else [terms], 1):
        fields: dict[object, object] = term if isinstance(term, dict) else {}
        meant, variants = fields.get("canonical"), fields.get("variants")
        if not isinstance(meant, str) or not isinstance(variants, list):
            raise SpeechCheckError(f"{path}: term {number} needs a canonical text and a list of variants")
        same_as |= {str(variant): meant for variant in variants}
    return same_as


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise SpeechCheckError(f"{path}: not UTF-8 text") from error


def _decode(path: Path, text: str) -> object:
    try:
        value: object = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise SpeechCheckError(f"{path}: not JSON: {error}") from error
    return value
