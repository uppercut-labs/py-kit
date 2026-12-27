"""A mix as a JSON file. Paths in it are relative to the file itself."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Final, TypeAlias

from uppercut_media_check import Span

from .ducking import Ducking
from .mix import Bed, Effect, Mix

Table: TypeAlias = Mapping[str, object]

DUCKING: Final[Ducking] = Ducking()


class PlanError(ValueError):
    """The plan cannot be used; the message says where it is wrong."""


def read_plan(path: str | Path) -> Mix:
    """Read a plan. A name that is not known is an error, so a typing mistake cannot pass for a default."""
    file: Path = Path(path)
    try:
        decoded: object = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PlanError(f"{file} cannot be read: {error}") from error
    plan: Table = _table(decoded, "the plan", {"voice", "duration", "speech", "ducking", "beds", "effects"})
    folder: Path = file.parent
    speech: tuple[Span, ...] | None = None
    if "speech" in plan:
        speech = tuple(_span(item, f"speech {number}") for number, item in enumerate(_list(plan, "speech"), 1))
    try:
        ducking: Ducking = _ducking(plan.get("ducking", {}))
    except PlanError:
        raise
    except ValueError as error:
        raise PlanError(f"ducking: {error}") from error
    return Mix(
        voice=folder / _text(plan, "voice", "the plan"),
        beds=tuple(_bed(item, f"bed {number}", folder) for number, item in enumerate(_list(plan, "beds"), 1)),
        effects=tuple(_effect(item, f"effect {number}", folder) for number, item in enumerate(_list(plan, "effects"), 1)),
        ducking=ducking,
        speech=speech,
        duration=_number(plan, "duration", "the plan", None),
    )


def _bed(value: object, where: str, folder: Path) -> Bed:
    known: set[str] = {"file", "from", "to", "under_voice_db", "fade_in", "fade_out", "offset"}
    table: Table = _table(value, where, known)
    return Bed(
        path=folder / _text(table, "file", where),
        start=_number(table, "from", where, 0.0) or 0.0,
        end=_number(table, "to", where, None),
        under_voice_db=_set_number(table, "under_voice_db", where, Bed.under_voice_db),
        fade_in_seconds=_set_number(table, "fade_in", where, Bed.fade_in_seconds),
        fade_out_seconds=_set_number(table, "fade_out", where, Bed.fade_out_seconds),
        offset_seconds=_set_number(table, "offset", where, 0.0),
    )


def _effect(value: object, where: str, folder: Path) -> Effect:
    table: Table = _table(value, where, {"file", "at", "gain_db", "clears_bed"})
    clears_bed: object = table.get("clears_bed", False)
    if not isinstance(clears_bed, bool):
        raise PlanError(f"{where}: clears_bed is true or false")
    if "at" not in table:
        raise PlanError(f"{where}: at is missing")
    return Effect(
        path=folder / _text(table, "file", where),
        at=_set_number(table, "at", where, 0.0),
        gain_db=_set_number(table, "gain_db", where, 0.0),
        clears_bed=clears_bed,
    )


def _ducking(value: object) -> Ducking:
    table: Table = _table(value, "ducking", {"depth_db", "attack", "hold", "release", "shortest_gap"})
    return Ducking(
        depth_db=_set_number(table, "depth_db", "ducking", DUCKING.depth_db),
        attack_seconds=_set_number(table, "attack", "ducking", DUCKING.attack_seconds),
        hold_seconds=_set_number(table, "hold", "ducking", DUCKING.hold_seconds),
        release_seconds=_set_number(table, "release", "ducking", DUCKING.release_seconds),
        shortest_gap_seconds=_set_number(table, "shortest_gap", "ducking", DUCKING.shortest_gap_seconds),
    )


def _table(value: object, where: str, known: set[str]) -> Table:
    if not isinstance(value, dict):
        raise PlanError(f"{where} is not an object")
    unknown: list[str] = sorted(set(map(str, value)) - known)
    if unknown:
        raise PlanError(f"{where}: {', '.join(unknown)} is not known; use {', '.join(sorted(known))}")
    return value


def _list(table: Table, name: str) -> list[object]:
    value: object = table.get(name, [])
    if not isinstance(value, list):
        raise PlanError(f"{name} is not a list")
    return value


def _text(table: Table, name: str, where: str) -> str:
    value: object = table.get(name)
    if not isinstance(value, str) or not value:
        raise PlanError(f"{where}: {name} is missing")
    return value


def _number(table: Table, name: str, where: str, default: float | None) -> float | None:
    value: object = table.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlanError(f"{where}: {name} is not a number")
    return float(value)


def _set_number(table: Table, name: str, where: str, default: float) -> float:
    value: float | None = _number(table, name, where, default)
    return default if value is None else value


def _span(value: object, where: str) -> Span:
    if not isinstance(value, list) or len(value) != 2:
        raise PlanError(f"{where} is not a start and an end, such as [1.5, 4]")
    table: Table = {"start": value[0], "end": value[1]}
    span: Span = Span(_set_number(table, "start", where, 0.0), _set_number(table, "end", where, 0.0))
    if span.end <= span.start:
        raise PlanError(f"{where} ends before it starts")
    return span
