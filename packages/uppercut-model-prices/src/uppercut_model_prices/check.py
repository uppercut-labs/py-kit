"""Finds prices that are missing or were read too long ago."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from .cost import today
from .table import ModelPrice, PriceTable, load_prices


def check_prices(
    model_ids: Sequence[str] | None = None, *, max_age_days: int, on: date | None = None, prices: PriceTable | None = None
) -> tuple[str, ...]:
    """One line for each model that has no price or whose price was read too long ago. Empty means all is well.

    `model_ids` are the ids your code sends. Left out, every price in the table is checked.
    """
    table: PriceTable = prices or load_prices()
    day: date = on or today()
    wanted: Sequence[str] = [model.id for model in table.models] if model_ids is None else model_ids
    if not wanted:
        raise ValueError("There are no models to check")
    if max_age_days < 0:
        raise ValueError("max_age_days must be 0 or more")
    problems: list[str] = []
    for model_id in wanted:
        model: ModelPrice | None = table.find(model_id)
        if model is None:
            problems.append(f"{model_id}: no price")
            continue
        age: int = (day - model.checked_on).days
        if age < 0:
            problems.append(f"{model_id}: marked as read on {model.checked_on}, which is after {day}")
        elif age > max_age_days:
            problems.append(f"{model_id}: read {age} days ago, on {model.checked_on}. Read {model.source} again")
    return tuple(problems)
