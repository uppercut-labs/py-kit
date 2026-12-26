"""Names and terms: how they are written, how they may be heard, and how a voice should say them."""

from __future__ import annotations

import json
from os import PathLike
from typing import Any

Glossary = dict[str, Any]
"""{"terms": [{"canonical": str, "variants": [str, ...], "why": str, "spoken": str (optional)}]}"""


class GlossaryError(ValueError):
    """A glossary file is unreadable or a term is incomplete."""


def load_glossary(path: str | PathLike[str] | None) -> Glossary:
    """Read and check a glossary file. No path gives an empty glossary. Raises GlossaryError naming the bad term."""
    if not path:
        return {"terms": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise GlossaryError(f"could not read glossary {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
        raise GlossaryError(f"glossary {path} must contain a terms array")

    def text(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    for i, term in enumerate(data["terms"]):
        if not isinstance(term, dict):
            raise GlossaryError(f"glossary term {i} must be an object")
        for key in ("canonical", "why"):
            if not text(term.get(key)):
                raise GlossaryError(f"glossary term {i} needs a non-empty {key} string")
        if not isinstance(term.get("variants"), list) or not all(map(text, term["variants"])):
            raise GlossaryError(f"glossary term {i} needs a variants array of non-empty strings")
        if "spoken" in term and not text(term["spoken"]):
            raise GlossaryError(f"glossary term {i} has an empty spoken field: write how the voice should say it")
    return data
