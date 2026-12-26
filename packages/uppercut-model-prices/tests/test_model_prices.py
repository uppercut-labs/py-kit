"""The cases shared with the TypeScript version, then the parts only Python has."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import pytest
from jsonschema import Draft202012Validator

from uppercut_model_prices import (
    Cost,
    ModelPrice,
    PriceTable,
    Rates,
    UnpricedError,
    Usage,
    check_prices,
    cost_ceiling,
    cost_of,
    load_prices,
    parse_prices,
)

CASES: Final[Path] = Path(__file__).parent / "cases"
TABLE: Final[PriceTable] = parse_prices((CASES / "table.json").read_text(encoding="utf-8"))

VENDOR_HOSTS: Final[dict[str, str]] = {
    "anthropic": "platform.claude.com",
    "google": "aistudio.google.com",
    "openai": "developers.openai.com",
}


class Example:
    """One shared case, with a checked reader for each kind of field."""

    def __init__(self, fields: dict[str, object]) -> None:
        self.fields: Final[dict[str, object]] = fields

    def text(self, name: str) -> str:
        value: object = self.fields[name]
        assert isinstance(value, str)
        return value

    def number(self, name: str) -> int:
        value: object = self.fields[name]
        assert isinstance(value, int)
        return value

    def optional_text(self, name: str) -> str | None:
        return self.text(name) if name in self.fields else None

    def day(self) -> date | None:
        text: str | None = self.optional_text("on")
        return None if text is None else date.fromisoformat(text)

    def usage(self) -> Usage:
        usage: object = self.fields["usage"]
        assert isinstance(usage, dict)
        assert usage.keys() <= {"inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens"}
        return Usage(usage["inputTokens"], usage["outputTokens"], usage.get("cacheReadTokens", 0), usage.get("cacheWriteTokens", {}))


def read_cases(name: str) -> list[object]:
    cases: object = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(cases, list) and cases, f"{name} has no cases"
    return [pytest.param(Example(case), id=case["name"]) for case in cases]


def outcome(run: Callable[[], object]) -> object:
    try:
        result: object = run()
    except UnpricedError as error:
        return error.reason
    except ValueError:
        return "invalid"
    if isinstance(result, Cost):
        return {"usd": result.usd, "microUsd": result.micro_usd, "isLongPrompt": result.is_long_prompt}
    return list(result) if isinstance(result, tuple) else result


def wanted(example: Example) -> object:
    return example.fields["want"] if "want" in example.fields else example.fields["fails"]


def price(example: Example, prices: PriceTable) -> Cost:
    is_batch: bool = example.fields.get("isBatch") is True
    return cost_of(example.text("model"), example.usage(), is_batch=is_batch, on=example.day(), prices=prices)


@pytest.mark.parametrize("example", read_cases("cost"))
def test_cost(example: Example) -> None:
    assert outcome(lambda: price(example, TABLE)) == wanted(example)


@pytest.mark.parametrize("example", read_cases("real-prices"))
def test_real_price(example: Example) -> None:
    assert outcome(lambda: price(example, load_prices())) == wanted(example)


@pytest.mark.parametrize("example", read_cases("ceiling"))
def test_ceiling(example: Example) -> None:
    def ceiling() -> Cost:
        return cost_ceiling(
            example.text("model"),
            prompt_tokens=example.number("promptTokens"),
            max_output_tokens=example.number("maxOutputTokens"),
            cache_write_duration=example.optional_text("cacheWriteDuration"),
            on=example.day(),
            prices=TABLE,
        )

    assert outcome(ceiling) == wanted(example)


@pytest.mark.parametrize("example", read_cases("check"))
def test_check(example: Example) -> None:
    ids: object = example.fields.get("modelIds")
    model_ids: list[str] | None = [str(model_id) for model_id in ids] if isinstance(ids, list) else None

    def check() -> tuple[str, ...]:
        return check_prices(model_ids, max_age_days=example.number("maxAgeDays"), on=example.day(), prices=TABLE)

    assert outcome(check) == wanted(example)


def test_the_table_and_the_test_prices_fit_the_schema() -> None:
    schema, table = (
        json.loads(resources.files("uppercut_model_prices").joinpath(name).read_text(encoding="utf-8"))
        for name in ("prices.schema.json", "prices.json")
    )
    validator: Draft202012Validator = Draft202012Validator(schema)
    validator.validate(table)
    validator.validate(json.loads((CASES / "table.json").read_text(encoding="utf-8")))
    broken: dict[str, object] = {**table["models"][0], "source": "seen somewhere"}
    assert not validator.is_valid({**table, "models": [broken]})


@pytest.mark.parametrize("model", load_prices().models, ids=lambda model: model.id)
def test_a_price_comes_from_its_vendor_and_holds_no_slip_of_a_digit(model: ModelPrice) -> None:
    assert urlsplit(model.source).hostname == VENDOR_HOSTS[model.vendor]
    for period in model.periods:
        long_standard: Rates | None = period.long_prompt.standard if period.long_prompt else None
        long_batch: Rates | None = period.long_prompt.batch if period.long_prompt else None
        for rates in (period.standard, period.batch, long_standard, long_batch):
            if rates is not None:
                assert rates.cache_read < rates.input < rates.output
                assert all(write > rates.input for write in rates.cache_write.values())
        for cheaper, dearer in ((period.batch, period.standard), (period.standard, long_standard), (period.batch, long_batch)):
            if cheaper is not None and dearer is not None:
                assert cheaper.input < dearer.input and cheaper.output < dearer.output


def run_command(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "uppercut_model_prices.cli", *arguments], capture_output=True, text=True, timeout=60, check=False
    )


def test_command_passes_for_known_models() -> None:
    result: subprocess.CompletedProcess[str] = run_command("--max-age-days", "100000", "claude-opus-5-6", "gpt-6-luna")
    assert (result.returncode, result.stdout) == (0, "2 prices checked, all read in the last 100000 days\n")
    everything: subprocess.CompletedProcess[str] = run_command("--max-age-days", "100000")
    assert everything.stdout.startswith(f"{len(load_prices().models)} prices checked")


def test_command_fails_for_an_unknown_model() -> None:
    result: subprocess.CompletedProcess[str] = run_command("--max-age-days", "100000", "claude-opus-5-6", "claude-opus-9")
    assert (result.returncode, result.stderr) == (1, "claude-opus-9: no price\n")


def test_command_refuses_a_negative_age() -> None:
    assert run_command("--max-age-days", "-1").returncode == 2


@pytest.mark.parametrize(
    ("old", "new", "place"),
    [
        ('"input": 2,', '"input": "2",', "models[0].periods[0].standard.input"),
        ('"overTokens": 100000', '"overTokens": 0', "models[1].periods[0].longPrompt.overTokens"),
        ('"batch": null }', '"batsh": null }', "models[2].periods[0].batch"),
        ('"checkedOn": "2026-06-01"', '"checkedOn": "June"', "June"),
    ],
)
def test_a_damaged_table_is_refused_by_place(old: str, new: str, place: str) -> None:
    text: str = (CASES / "table.json").read_text(encoding="utf-8")
    assert old in text
    with pytest.raises(ValueError) as caught:
        parse_prices(text.replace(old, new, 1))
    assert place in str(caught.value)


def test_a_table_without_models_is_refused() -> None:
    with pytest.raises(ValueError, match="models is empty"):
        parse_prices('{"models": []}')
