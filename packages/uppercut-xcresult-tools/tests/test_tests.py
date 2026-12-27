"""Listing tests. The JSON files are real output of Xcode 16, 26 and 27."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from uppercut_xcresult_tools import InputError, TestCase, TestReport, read_tests
from uppercut_xcresult_tools.cli import main

from .conftest import DATA


def tree(*nodes: dict[str, object], result: str = "Passed") -> dict[str, object]:
    return {"testNodes": [{"nodeType": "Test Plan", "name": "Plan", "result": result, "children": list(nodes)}]}


def suite(*cases: dict[str, object]) -> dict[str, object]:
    return {"nodeType": "UI test bundle", "name": "ShopUITests", "children": [{"nodeType": "Test Suite", "name": "CartTests", "children": list(cases)}]}


def case(name: str, result: str, *children: dict[str, object]) -> dict[str, object]:
    return {"nodeType": "Test Case", "name": name, "nodeIdentifier": f"CartTests/{name}", "result": result, "children": list(children)}


def write(folder: Path, document: object) -> Path:
    file: Path = folder / "tests.json"
    file.write_text(json.dumps(document), encoding="utf-8")
    return file


@pytest.mark.parametrize("version", ["16", "26", "27"])
def test_every_xcode_gives_failures_with_their_place(version: str) -> None:
    report: TestReport = read_tests(DATA / f"tests-xcode{version}.json")
    failed: list[TestCase] = [item for item in report.cases if item.result == "Failed"]
    assert failed
    for item in failed:
        assert item.messages, item.path
        assert all(message.split(":")[0].endswith(".swift") and message.split(":")[1].isdigit() for message in item.messages), item.messages
    assert any(item.seconds > 0 for item in report.cases)
    assert not [item for item in report.cases if item.result == "Skipped" and item.messages]


def test_the_message_of_a_retried_test_is_found_below_its_tries(tmp_path: Path) -> None:
    tries: list[dict[str, object]] = [
        {"nodeType": "Repetition", "name": "First Run", "result": "Failed", "children": [{"nodeType": "Failure Message", "name": "Cart.swift:4: no"}]},
        {"nodeType": "Repetition", "name": "Retry 1", "result": "Passed"},
    ]
    report: TestReport = read_tests(write(tmp_path, tree(suite(case("testPay()", "Passed", *tries)))))
    assert report.cases[0].messages == ("Cart.swift:4: no",)
    assert report.cases[0].needed_retry
    assert report.problems() == []


def test_a_failure_makes_exit_1_and_prints_the_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tests", str(DATA / "tests-xcode27.json")]) == 1
    printed: str = capsys.readouterr().out
    assert "FastlaneTrainerExampleTests.swift:232: Expectation failed: longPost.count <= 500" in printed


def test_a_run_without_tests_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tests", str(write(tmp_path, tree()))]) == 1
    assert "no test ran" in capsys.readouterr().err


def test_a_run_that_skipped_everything_fails(tmp_path: Path) -> None:
    assert read_tests(write(tmp_path, tree(suite(case("testPay()", "Skipped"))))).problems() == ["no test ran, 1 were skipped"]


def test_a_crash_outside_every_test_fails(tmp_path: Path) -> None:
    crash: dict[str, object] = {"nodeType": "Failure Message", "name": "ShopUITests-Runner crashed while launching"}
    report: TestReport = read_tests(write(tmp_path, tree(suite(case("testPay()", "Passed")), crash)))
    assert report.problems() == ["outside a test: ShopUITests-Runner crashed while launching"]


def test_a_failed_plan_without_a_failed_test_fails(tmp_path: Path) -> None:
    report: TestReport = read_tests(write(tmp_path, tree(suite(case("testPay()", "Passed")), result="Failed")))
    assert report.problems() == ["Xcode says the run failed, but names no test"]


def test_a_required_test_has_to_have_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file: Path = write(tmp_path, tree(suite(case("testPay()", "Passed"), case("testSkip()", "Skipped"))))
    assert main(["tests", str(file), "--require", "ShopUITests/CartTests/testPay"]) == 0
    assert main(["tests", str(file), "--require", "ShopUITests/CartTests/testPya"]) == 1
    assert "ShopUITests/CartTests/testPya did not run" in capsys.readouterr().err
    assert main(["tests", str(file), "--require", "ShopUITests/CartTests/testSkip()"]) == 1


def test_minutes_in_text_are_read(tmp_path: Path) -> None:
    slow: dict[str, object] = {**case("testPay()", "Passed"), "duration": "1m 5s"}
    assert read_tests(write(tmp_path, tree(suite(slow)))).cases[0].seconds == 65


@pytest.mark.usefixtures("mac")
def test_a_bundle_goes_through_xcresulttool(bundle: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (bundle / "tests.json").write_text(json.dumps(tree(suite(case("testPay()", "Passed")))), encoding="utf-8")
    assert main(["tests", str(bundle), "--json"]) == 0
    printed: dict[str, object] = json.loads(capsys.readouterr().out)
    assert printed["passed"] is True


@pytest.mark.usefixtures("mac")
def test_a_failing_xcresulttool_is_exit_3(bundle: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tests", str(bundle)]) == 3
    assert "File not found at path" in capsys.readouterr().err


def test_without_a_mac_a_bundle_is_exit_3(bundle: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(bundle))
    assert main(["tests", str(bundle)]) == 3
    assert "Mac with Xcode 16" in capsys.readouterr().err


def test_other_json_and_cut_off_json_are_exit_2(tmp_path: Path) -> None:
    assert main(["tests", str(write(tmp_path, {"actions": []}))]) == 2
    (tmp_path / "cut.json").write_text('{"testNodes": [', encoding="utf-8")
    assert main(["tests", str(tmp_path / "cut.json")]) == 2
    with pytest.raises(InputError, match="not a result bundle"):
        read_tests(tmp_path)
