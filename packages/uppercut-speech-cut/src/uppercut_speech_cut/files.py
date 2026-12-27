"""Plans on disk, so that a person can read one before it is rendered."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

from uppercut_transcript import TranscriptError, Word, parse_transcript, to_json

from .cut import Cut, Gap, Part, Piece, SpeechCutError, refuse_to_overwrite
from .plan import Plan


@dataclass(frozen=True)
class SavedCut:
    """What rendering needs from a plan."""

    cut: Cut
    sources: Mapping[str, Path]
    words: tuple[Word, ...]


def write_plan(path: Path, plan: Plan, sources: Mapping[str, Path]) -> None:
    """Writes a plan as JSON. The recordings are named from the plan's own folder, so both can move together."""
    refuse_to_overwrite(path, sources.values())
    folder: Path = path.resolve().parent
    value: dict[str, object] = {
        "fps": str(plan.cut.fps),
        "sources": {
            name: _seen_from(folder, source.resolve()) for name, source in sources.items()
        },
        "parts": [{"gap": part.frames} if isinstance(part, Gap) else asdict(part) for part in plan.cut.parts],
        "removed": [asdict(removal) for removal in plan.removed],
        "suggested": [asdict(removal) for removal in plan.suggested],
        "hard_cuts_ms": list(plan.hard_cuts_ms),
        "words": to_json(plan.words),
    }
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _seen_from(folder: Path, source: Path) -> str:
    """The way to a recording from the plan's folder, or its whole path when Windows has it on another drive."""
    try:
        return Path(os.path.relpath(source, folder)).as_posix()
    except ValueError:
        return source.as_posix()


def read_plan(path: Path) -> SavedCut:
    """Reads a plan back, also one that was edited by hand."""
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise TypeError("expected an object")
        sources: dict[str, Path] = {str(name): path.parent / str(source) for name, source in value["sources"].items()}
        cut: Cut = Cut(Fraction(str(value["fps"])), tuple(_part(part) for part in value["parts"]))
        return SavedCut(cut, sources, parse_transcript(value.get("words", [])).words)
    except (
        KeyError,
        TypeError,
        AttributeError,
        ValueError,
        ZeroDivisionError,
        RecursionError,
        TranscriptError,
        SpeechCutError,
    ) as error:
        raise SpeechCutError(f"{path} is not a saved cut: {error}") from error


def _part(value: Mapping[str, object]) -> Part:
    if "gap" in value:
        return Gap(_frame(value["gap"]))
    return Piece(str(value["source"]), _frame(value["start"]), _frame(value["end"]))


def _frame(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{value!r} is not a frame number")
    return value
