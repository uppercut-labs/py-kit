"""Budgets and baselines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import pytest
from uppercut_xcresult_tools.cli import main

TEST: Final[str] = "SearchUITests/testTyping()"
LOG: Final[str] = (
    "Test Case '-[ShopTests.SearchTests testFind]' measured [Clock Monotonic Time, s] average: 0.034, relative standard deviation: 10.8%, "
    'values: [0.030, 0.040], performanceMetricID:com.apple.dt.XCTMetric_Clock.time.monotonic, baselineName: "", polarity: prefers smaller\n'
)


def metrics(folder: Path, samples: list[float], unit: str = "s", runs: int = 1, names: tuple[str, ...] = ("Typing",)) -> Path:
    found: list[dict[str, object]] = [{"displayName": name, "identifier": "com.example", "measurements": samples, "unitOfMeasurement": unit} for name in names]
    run: dict[str, object] = {"device": {"deviceName": "Shop iPhone"}, "metrics": found}
    file: Path = folder / "metrics.json"
    file.write_text(json.dumps([{"testIdentifier": TEST, "testRuns": [run] * runs}]), encoding="utf-8")
    return file


def budgets(folder: Path, **changes: object) -> Path:
    budget: dict[str, object] = {"test": TEST, "unit": "s", "samples": 20, "statistic": "p95", "limit": 0.05, **changes}
    file: Path = folder / "budgets.json"
    file.write_text(json.dumps({"budgets": [budget]}), encoding="utf-8")
    return file


def check(folder: Path, file: Path, **changes: object) -> int:
    return main(["perf-check", str(file), "--budgets", str(budgets(folder, **changes))])


def test_one_slow_sample_in_twenty_is_inside_p95_but_two_are_not(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check(tmp_path, metrics(tmp_path, [0.02] * 19 + [0.09])) == 0
    assert "PASS SearchUITests/testTyping() (p95): 0.02 s (limit <= 0.05)" in capsys.readouterr().out
    assert check(tmp_path, metrics(tmp_path, [0.02] * 18 + [0.051, 0.09])) == 1
    assert "0.051 s (limit <= 0.05)" in capsys.readouterr().out


def test_max_mean_and_milliseconds(tmp_path: Path) -> None:
    file: Path = metrics(tmp_path, [10, 30], unit="ms")
    assert check(tmp_path, file, samples=2, statistic="max", limit=0.03) == 0
    assert check(tmp_path, file, samples=2, statistic="max", limit=0.03, exclusive=True) == 1
    assert check(tmp_path, file, samples=2, statistic="mean", limit=0.019) == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"samples": 3}, "expected 3 measurements, found 2"),
        ({"unit": "ms/s"}, "measured in s, but the budget is in ms/s"),
        ({"test": "SearchUITests/testTypo()"}, "found 0"),
        ({"metric": "Scrolling"}, "found 0"),
    ],
)
def test_a_budget_without_its_number_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str], change: dict[str, object], message: str) -> None:
    assert check(tmp_path, metrics(tmp_path, [0.01, 0.01]), **{"samples": 2, **change}) == 1
    assert message in capsys.readouterr().out


def test_two_runs_or_two_metrics_need_a_choice(tmp_path: Path) -> None:
    assert check(tmp_path, metrics(tmp_path, [0.01], runs=2), samples=1) == 1
    both: Path = metrics(tmp_path, [0.01], names=("Typing", "Memory"))
    assert check(tmp_path, both, samples=1) == 1
    assert check(tmp_path, both, samples=1, metric="Typing") == 0


@pytest.mark.parametrize(
    "change", [{"statistic": "median"}, {"limit": -1}, {"limit": True}, {"samples": 0}, {"unit": "MB"}, {"tests": "typo"}, {"exclusive": 1}]
)
def test_a_wrong_budget_is_exit_2(tmp_path: Path, change: dict[str, object]) -> None:
    assert check(tmp_path, metrics(tmp_path, [0.01]), **change) == 2


def test_an_empty_budget_file_is_exit_2(tmp_path: Path) -> None:
    (tmp_path / "none.json").write_text('{"budgets": []}', encoding="utf-8")
    assert main(["perf-check", str(metrics(tmp_path, [1])), "--budgets", str(tmp_path / "none.json")]) == 2


def test_nan_is_no_measurement(tmp_path: Path) -> None:
    assert check(tmp_path, metrics(tmp_path, [float("nan")]), samples=1) == 2


def test_recording_replaces_only_the_same_surface(tmp_path: Path) -> None:
    into: Path = tmp_path / "perf" / "baselines.json"
    log: Path = tmp_path / "core.log"
    log.write_text(LOG, encoding="utf-8")
    assert main(["perf-record", f"iphone={metrics(tmp_path, [1, 3])}", f"core={log}", "--into", str(into), "--commit", "aaa"]) == 0
    assert main(["perf-record", f"iphone={metrics(tmp_path, [5])}", "--into", str(into), "--commit", "bbb"]) == 0
    entries: list[dict[str, object]] = json.loads(into.read_text(encoding="utf-8"))
    assert [(entry["surface"], entry["commit"], entry["iterations"]) for entry in entries] == [("core", "aaa", 2), ("iphone", "bbb", 1)]
    assert entries[0]["test"] == "ShopTests/SearchTests/testFind()"
    assert entries[0]["average"] == pytest.approx(0.035)
    assert entries[0]["standardDeviation"] == pytest.approx(0.0070710678)


def test_a_broken_baseline_file_is_not_replaced(tmp_path: Path) -> None:
    into: Path = tmp_path / "baselines.json"
    into.write_text("<<<<<<< HEAD\n[]", encoding="utf-8")
    assert main(["perf-record", f"iphone={metrics(tmp_path, [1])}", "--into", str(into), "--commit", "aaa"]) == 2
    assert into.read_text(encoding="utf-8").startswith("<<<<<<<")


def test_recording_nothing_fails(tmp_path: Path) -> None:
    assert main(["perf-record", f"iphone={metrics(tmp_path, [])}", "--into", str(tmp_path / "b.json"), "--commit", "a"]) == 1
    assert not (tmp_path / "b.json").exists()
    assert main(["perf-record", "iphone", "--into", str(tmp_path / "b.json"), "--commit", "a"]) == 2


@pytest.mark.usefixtures("mac")
def test_a_bundle_gives_its_metrics(bundle: Path, tmp_path: Path) -> None:
    metrics(bundle, [0.01])
    assert check(tmp_path, bundle, samples=1) == 0


def test_memory_that_was_given_back_is_a_number_too(tmp_path: Path) -> None:
    """The line is the one that XCTest printed for an app that used less memory at the end of a run than at its start."""
    log: Path = tmp_path / "core.log"
    log.write_text(
        "/work/Tests.mm:134: Test Case '-[Tests test_forward]' measured [Memory Physical, kB] average: -29.491, relative standard deviation: "
        "-228.792%, values: [-49.152000, -16.384000, 16.384000, 49.152000, -147.456000], performanceMetricID:com.apple.dt.XCTMetric_Memory.physical\n",
        encoding="utf-8",
    )
    into: Path = tmp_path / "baselines.json"
    inputs: list[str] = [f"core={log}", f"iphone={metrics(tmp_path, [-16.384, 0], unit='kB')}"]
    assert main(["perf-record", *inputs, "--into", str(into), "--commit", "aaa"]) == 0
    assert main(["perf-record", *inputs, "--into", str(into), "--commit", "bbb"]) == 0
    entries: list[dict[str, object]] = json.loads(into.read_text(encoding="utf-8"))
    assert [entry["average"] for entry in entries] == [pytest.approx(-29.4912), pytest.approx(-8.192)]
