"""The price table: what an entry holds, and how the file is read."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from functools import cache
from importlib.resources import files
from types import MappingProxyType
from typing import Final, Literal, TypeAlias, TypeVar

MICRO_PER_UNIT: Final[int] = 1_000_000

UnpricedReason: TypeAlias = Literal["unknown-model", "no-batch-price", "no-cache-write-price"]
Item = TypeVar("Item")


class UnpricedError(LookupError):
    """The table has no price for what was asked.

    There is no fallback price, because a guess would look like a fact.
    """

    def __init__(self, reason: UnpricedReason, message: str) -> None:
        super().__init__(message)
        self.reason: Final[UnpricedReason] = reason


@dataclass(frozen=True)
class Rates:
    """US dollars per million tokens. `cache_write` goes by how long the cache is kept, such as `5m`."""

    input: float
    cache_read: float
    cache_write: Mapping[str, float]
    output: float


@dataclass(frozen=True)
class LongPromptRates:
    """What a whole request pays once its prompt, cached parts included, is over `over_tokens`."""

    over_tokens: int
    standard: Rates
    batch: Rates | None


@dataclass(frozen=True)
class PricePeriod:
    """Prices from `starts_on`, or from as far back as is known when that is None."""

    starts_on: date | None
    standard: Rates
    batch: Rates | None
    long_prompt: LongPromptRates | None


@dataclass(frozen=True)
class ModelPrice:
    """One model: its prices, the vendor's page that states them and the day it was last read."""

    id: str
    aliases: tuple[str, ...]
    vendor: str
    source: str
    checked_on: date
    note: str | None
    periods: tuple[PricePeriod, ...]


@dataclass(frozen=True)
class PriceTable:
    """Every model that has a price."""

    models: tuple[ModelPrice, ...]

    def find(self, model_id: str) -> ModelPrice | None:
        """The model with this id or documented alias."""
        return next((model for model in self.models if model_id == model.id or model_id in model.aliases), None)


def _record(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} is not an object")
    return {str(name): field for name, field in value.items()}


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{where} is not text")
    return value


def _price(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{where} is not a price")
    return float(value)


def _items(value: object, where: str, parse: Callable[[object, str], Item]) -> tuple[Item, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{where} is not a list")
    return tuple(parse(item, f"{where}[{index}]") for index, item in enumerate(value))


def _rates(value: object, where: str) -> Rates:
    fields: dict[str, object] = _record(value, where)
    writes: dict[str, object] = _record(fields.get("cacheWrite"), f"{where}.cacheWrite")
    return Rates(
        input=_price(fields.get("input"), f"{where}.input"),
        cache_read=_price(fields.get("cacheRead"), f"{where}.cacheRead"),
        cache_write=MappingProxyType({kept: _price(rate, f"{where}.cacheWrite.{kept}") for kept, rate in writes.items()}),
        output=_price(fields.get("output"), f"{where}.output"),
    )


def _batch_rates(fields: Mapping[str, object], where: str) -> Rates | None:
    # The field must be there: a missing batch price and "no batch sold" are different facts.
    return None if "batch" in fields and fields["batch"] is None else _rates(fields.get("batch"), f"{where}.batch")


def _long_prompt(value: object, where: str) -> LongPromptRates:
    fields: dict[str, object] = _record(value, where)
    over_tokens: object = fields.get("overTokens")
    if isinstance(over_tokens, bool) or not isinstance(over_tokens, int) or over_tokens < 1:
        raise ValueError(f"{where}.overTokens is not a number of tokens")
    return LongPromptRates(over_tokens, _rates(fields.get("standard"), f"{where}.standard"), _batch_rates(fields, where))


def _period(value: object, where: str) -> PricePeriod:
    fields: dict[str, object] = _record(value, where)
    starts_on: object = fields.get("startsOn")
    return PricePeriod(
        starts_on=None if starts_on is None else date.fromisoformat(_text(starts_on, f"{where}.startsOn")),
        standard=_rates(fields.get("standard"), f"{where}.standard"),
        batch=_batch_rates(fields, where),
        long_prompt=_long_prompt(fields["longPrompt"], f"{where}.longPrompt") if "longPrompt" in fields else None,
    )


def _model(value: object, where: str) -> ModelPrice:
    fields: dict[str, object] = _record(value, where)
    return ModelPrice(
        id=_text(fields.get("id"), f"{where}.id"),
        aliases=_items(fields.get("aliases"), f"{where}.aliases", _text),
        vendor=_text(fields.get("vendor"), f"{where}.vendor"),
        source=_text(fields.get("source"), f"{where}.source"),
        checked_on=date.fromisoformat(_text(fields.get("checkedOn"), f"{where}.checkedOn")),
        note=_text(fields["note"], f"{where}.note") if "note" in fields else None,
        periods=_items(fields.get("periods"), f"{where}.periods", _period),
    )


def parse_prices(text: str) -> PriceTable:
    """Read a price table from JSON text. Raises ValueError, naming the place, when it is not one."""
    data: object = json.loads(text)
    models: tuple[ModelPrice, ...] = _items(_record(data, "prices").get("models"), "models", _model)
    if not models:
        raise ValueError("models is empty")
    return PriceTable(models)


@cache
def load_prices() -> PriceTable:
    """The table that comes with the package."""
    return parse_prices(files(__package__).joinpath("prices.json").read_text(encoding="utf-8"))
