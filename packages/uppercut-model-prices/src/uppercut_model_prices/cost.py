"""What a request costs at list price."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from .table import MICRO_PER_UNIT, LongPromptRates, ModelPrice, PricePeriod, PriceTable, Rates, UnpricedError, load_prices


@dataclass(frozen=True)
class Usage:
    """What one request used.

    `input_tokens` are the prompt tokens neither read from a cache nor written to one.
    `cache_write_tokens` go by how long the cache is kept, such as `{"5m": 1200}`.
    `output_tokens` include thinking or reasoning tokens.
    """

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Cost:
    """`micro_usd` is millionths of a dollar, rounded up, so that a sum of them never comes out under the bill."""

    usd: float
    micro_usd: int
    is_long_prompt: bool


def today() -> date:
    """Today in UTC."""
    return datetime.now(timezone.utc).date()


def _check_tokens(name: str, count: object) -> None:
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError(f"{name} must be a whole number of tokens, 0 or more")


def _period_on(model: ModelPrice, day: date) -> PricePeriod:
    for period in reversed(model.periods):
        if period.starts_on is None or period.starts_on <= day:
            return period
    raise UnpricedError("unknown-model", f"No price for {model.id} on {day}")


def _exact_cost(tokens: int, usd_per_million: float) -> int:
    """Tokens times dollars per million, in millionths of a millionth of a dollar, so that the sum is exact."""
    return tokens * round(usd_per_million * MICRO_PER_UNIT)


def cost_of(
    model_id: str, usage: Usage, *, is_batch: bool = False, on: date | None = None, prices: PriceTable | None = None
) -> Cost:
    """The cost of one request.

    `on` is the day of the request, today in UTC when left out. `prices` is another table, such as one with
    your own contract's rates. Raises UnpricedError when the table has no price for a part of the request.
    """
    model: ModelPrice | None = (prices or load_prices()).find(model_id)
    if model is None:
        raise UnpricedError("unknown-model", f"No price for {model_id}")
    period: PricePeriod = _period_on(model, on or today())
    _check_tokens("input_tokens", usage.input_tokens)
    _check_tokens("cache_read_tokens", usage.cache_read_tokens)
    _check_tokens("output_tokens", usage.output_tokens)
    for kept, tokens in usage.cache_write_tokens.items():
        _check_tokens(f"cache_write_tokens[{kept}]", tokens)
    prompt_tokens: int = usage.input_tokens + usage.cache_read_tokens + sum(usage.cache_write_tokens.values())
    long_prompt: LongPromptRates | None = period.long_prompt
    is_long_prompt: bool = long_prompt is not None and prompt_tokens > long_prompt.over_tokens
    tier: PricePeriod | LongPromptRates = long_prompt if long_prompt is not None and is_long_prompt else period
    rates: Rates | None = tier.batch if is_batch else tier.standard
    if rates is None:
        raise UnpricedError("no-batch-price", f"No batch price for {model_id}")
    exact: int = (
        _exact_cost(usage.input_tokens, rates.input)
        + _exact_cost(usage.cache_read_tokens, rates.cache_read)
        + _exact_cost(usage.output_tokens, rates.output)
    )
    for kept, tokens in usage.cache_write_tokens.items():
        # A count of 0 needs no price: vendors report durations that were not used.
        if tokens == 0:
            continue
        if kept not in rates.cache_write:
            raise UnpricedError("no-cache-write-price", f"No price for a {kept} cache write on {model_id}")
        exact += _exact_cost(tokens, rates.cache_write[kept])
    return Cost(usd=exact / MICRO_PER_UNIT**2, micro_usd=-(-exact // MICRO_PER_UNIT), is_long_prompt=is_long_prompt)


def cost_ceiling(
    model_id: str,
    *,
    prompt_tokens: int,
    max_output_tokens: int,
    cache_write_duration: str | None = None,
    is_batch: bool = False,
    on: date | None = None,
    prices: PriceTable | None = None,
) -> Cost:
    """The most one request can cost, for a budget to set aside before it is sent.

    It takes the whole prompt as uncached, or as written to the cache when that costs more, and all output used.
    """
    uncached: Cost = cost_of(model_id, Usage(prompt_tokens, max_output_tokens), is_batch=is_batch, on=on, prices=prices)
    if cache_write_duration is None:
        return uncached
    usage: Usage = Usage(0, max_output_tokens, cache_write_tokens={cache_write_duration: prompt_tokens})
    written: Cost = cost_of(model_id, usage, is_batch=is_batch, on=on, prices=prices)
    return max(uncached, written, key=lambda cost: cost.usd)
