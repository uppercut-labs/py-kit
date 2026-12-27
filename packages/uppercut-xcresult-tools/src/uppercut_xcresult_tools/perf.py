"""Performance numbers of a test run: hold them against budgets, or keep them as baselines in a file you commit."""

from __future__ import annotations

import json
import math
import re
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from .bundle import InputError, as_list, as_object, measured, number_of, read_json, test_results, text_of

UNITS: Final[Mapping[str, tuple[str, float]]] = {
    "s": ("s", 1),
    "sec": ("s", 1),
    "seconds": ("s", 1),
    "ms": ("s", 0.001),
    "milliseconds": ("s", 0.001),
    "ms/s": ("ms/s", 1),
    "milliseconds per second": ("ms/s", 1),
}
# Test Case '-[ShopTests.SearchTests testFind]' measured [Clock Monotonic Time, s] average: 0.034, ... values: [0.030, 0.031], ...
LOG_LINE: Final[re.Pattern[str]] = re.compile(
    r"Test Case '-\[(?P<test>[^\]]+)\]' measured \[(?P<metric>[^,\]]+), (?P<unit>[^\]]+)\].*?values: \[(?P<values>[^\]]*)\]"
)


def _p95(samples: Sequence[float]) -> float:
    return sorted(samples)[math.ceil(len(samples) * 0.95) - 1]


STATISTICS: Final[Mapping[str, Callable[[Sequence[float]], float]]] = {"mean": statistics.fmean, "max": max, "p95": _p95}


@dataclass(frozen=True)
class Metric:
    """One metric of one run of one test, in the unit Xcode wrote."""

    test: str
    name: str
    unit: str
    samples: tuple[float, ...]


@dataclass(frozen=True)
class Budget:
    """The most a number may be. `metric` can stay out when the test measures one thing."""

    test: str
    unit: str
    samples: int
    statistic: str
    limit: float
    metric: str | None = None
    exclusive: bool = False


@dataclass(frozen=True)
class BudgetResult:
    """How one budget came out. `actual` is None when there was nothing to compare, and `problem` then says why."""

    budget: Budget
    actual: float | None
    problem: str | None

    @property
    def passed(self) -> bool:
        """Whether the number was there and within its limit."""
        if self.actual is None:
            return False
        return self.actual < self.budget.limit if self.budget.exclusive else self.actual <= self.budget.limit

    def line(self) -> str:
        """The result as one line of text."""
        label: str = f"{self.budget.test} {self.budget.metric + ' ' if self.budget.metric else ''}({self.budget.statistic})"
        if self.actual is None:
            return f"FAIL {label}: {self.problem}"
        sign: str = "<" if self.budget.exclusive else "<="
        return f"{'PASS' if self.passed else 'FAIL'} {label}: {self.actual:.6g} {self.budget.unit} (limit {sign} {self.budget.limit:g})"


@dataclass(frozen=True)
class Baseline:
    """One recorded number, as the baseline file keeps it."""

    surface: str
    test: str
    metric: str
    average: float
    standardDeviation: float
    unit: str
    iterations: int
    commit: str


def read_metrics(path: Path) -> list[Metric]:
    """The metrics in a result bundle, in a file with xcresulttool's metrics JSON, or in the log of `swift test`."""
    if path.suffix == ".log":
        return _metrics_of_log(path)
    found: list[Metric] = []
    for item in as_list(test_results(path, "metrics"), f"the metrics of {path}"):
        test: Mapping[str, object] = as_object(item, "a test with metrics")
        identifier: str = text_of(test, "testIdentifier", "a test with metrics")
        for run in as_list(test.get("testRuns"), f"the runs of {identifier}"):
            for metric in as_list(as_object(run, "a test run").get("metrics", []), f"the metrics of {identifier}"):
                found.append(_metric(identifier, as_object(metric, f"a metric of {identifier}")))
    return found


def _metric(test: str, record: Mapping[str, object]) -> Metric:
    name: str = text_of(record, "displayName", f"a metric of {test}")
    where: str = f"a measurement of {name} in {test}"
    samples: tuple[float, ...] = tuple(measured(value, where) for value in as_list(record.get("measurements"), f"the measurements of {name}"))
    return Metric(test, name, text_of(record, "unitOfMeasurement", f"{name} in {test}"), samples)


def _metrics_of_log(path: Path) -> list[Metric]:
    try:
        text: str = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise InputError(f"cannot read {path}: {error}") from error
    found: list[Metric] = []
    for match in LOG_LINE.finditer(text):
        test: str = match["test"].replace(".", "/").replace(" ", "/") + "()"
        try:
            samples: tuple[float, ...] = tuple(float(value) for value in match["values"].split(","))
        except ValueError as error:
            raise InputError(f"{path}: the values of {test} are not numbers") from error
        found.append(Metric(test, match["metric"], match["unit"], samples))
    return found


def read_budgets(path: Path) -> list[Budget]:
    """The budgets in a JSON file: {"budgets": [{"test", "metric", "unit", "samples", "statistic", "limit", "exclusive"}]}."""
    items: Sequence[object] = as_list(as_object(read_json(path), str(path)).get("budgets"), f'"budgets" in {path}')
    if not items:
        raise InputError(f"{path} holds no budget")
    return [_budget(as_object(item, "a budget")) for item in items]


def _budget(record: Mapping[str, object]) -> Budget:
    test: str = text_of(record, "test", "a budget")
    where: str = f"the budget for {test}"
    unknown: set[str] = set(record) - {"test", "metric", "unit", "samples", "statistic", "limit", "exclusive"}
    if unknown:
        raise InputError(f"{where} has an unknown key: {', '.join(sorted(unknown))}")
    statistic: str = text_of(record, "statistic", where)
    if statistic not in STATISTICS:
        raise InputError(f"{where}: the statistic is one of {', '.join(STATISTICS)}, not {statistic}")
    unit: str = text_of(record, "unit", where)
    if unit not in {base for base, _ in UNITS.values()}:
        raise InputError(f"{where}: the unit is s or ms/s, not {unit}")
    samples: object = record.get("samples")
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        raise InputError(f'{where}: "samples" is how many measurements there must be, 1 or more')
    exclusive: object = record.get("exclusive", False)
    if not isinstance(exclusive, bool):
        raise InputError(f'{where}: "exclusive" is true or false')
    return Budget(
        test=test,
        unit=unit,
        samples=samples,
        statistic=statistic,
        limit=number_of(record.get("limit"), f"the limit of {test}"),
        metric=text_of(record, "metric", where) if "metric" in record else None,
        exclusive=exclusive,
    )


def check_budgets(metrics: Sequence[Metric], budgets: Iterable[Budget]) -> list[BudgetResult]:
    """Every budget against the run. A test that is missing, ran twice or measured too little fails its budget."""
    return [_check(metrics, budget) for budget in budgets]


def _check(metrics: Sequence[Metric], budget: Budget) -> BudgetResult:
    matching: list[Metric] = [m for m in metrics if m.test == budget.test and budget.metric in (None, m.name)]
    if len(matching) != 1:
        names: str = ", ".join(m.name for m in matching)
        return BudgetResult(budget, None, f"expected one measured metric, found {len(matching)}" + (f": {names}" if names else ""))
    metric: Metric = matching[0]
    unit, factor = UNITS.get(metric.unit, (metric.unit, 1))
    if unit != budget.unit:
        return BudgetResult(budget, None, f"measured in {metric.unit}, but the budget is in {budget.unit}")
    if len(metric.samples) != budget.samples:
        return BudgetResult(budget, None, f"expected {budget.samples} measurements, found {len(metric.samples)}")
    return BudgetResult(budget, STATISTICS[budget.statistic]([sample * factor for sample in metric.samples]), None)


def read_baselines(path: Path) -> list[Baseline]:
    """The baseline file, or an empty list when there is none yet. A broken file is an error, never a fresh start."""
    if not path.exists():
        return []
    found: list[Baseline] = []
    for item in as_list(read_json(path), str(path)):
        record: Mapping[str, object] = as_object(item, "a baseline")
        test: str = text_of(record, "test", "a baseline")
        where: str = f"the baseline of {test}"
        found.append(
            Baseline(
                surface=text_of(record, "surface", where),
                test=test,
                metric=text_of(record, "metric", where),
                average=measured(record.get("average"), where),
                standardDeviation=number_of(record.get("standardDeviation"), where),
                unit=text_of(record, "unit", where),
                iterations=int(number_of(record.get("iterations"), where)),
                commit=text_of(record, "commit", where),
            )
        )
    return found


def merge_baselines(old: Iterable[Baseline], metrics: Iterable[Metric], surface: str, commit: str) -> list[Baseline]:
    """The baselines with this run's numbers in place of the ones for the same surface, test and metric, sorted."""
    merged: dict[tuple[str, str, str], Baseline] = {(entry.surface, entry.test, entry.metric): entry for entry in old}
    for metric in metrics:
        if metric.samples:
            merged[(surface, metric.test, metric.name)] = Baseline(
                surface=surface,
                test=metric.test,
                metric=metric.name,
                average=statistics.fmean(metric.samples),
                standardDeviation=statistics.stdev(metric.samples) if len(metric.samples) > 1 else 0.0,
                unit=metric.unit,
                iterations=len(metric.samples),
                commit=commit,
            )
    return [merged[key] for key in sorted(merged)]


def write_baselines(path: Path, baselines: Iterable[Baseline]) -> None:
    """Writes the baseline file whole, with its keys in order so that a diff shows only what changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part: Path = path.with_name(path.name + ".part")
    part.write_text(json.dumps([asdict(entry) for entry in baselines], indent=2, sort_keys=True) + "\n", encoding="utf-8")
    part.replace(path)
