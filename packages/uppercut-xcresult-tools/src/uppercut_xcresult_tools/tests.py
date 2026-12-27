"""The tests in a result bundle: what ran, how it ended and what a failure said."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .bundle import InputError, as_list, as_object, number_of, test_results, text_of

FAILED: Final[str] = "Failed"
SKIPPED: Final[str] = "Skipped"
SECONDS_IN: Final[Mapping[str, float]] = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
DURATION_PART: Final[re.Pattern[str]] = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ms|h|m|s)")


@dataclass(frozen=True)
class TestCase:
    """One test, with every try and every set of arguments taken together."""

    __test__ = False  # Keeps pytest from collecting it.

    target: str
    identifier: str
    name: str
    result: str
    seconds: float
    messages: tuple[str, ...]

    @property
    def path(self) -> str:
        """Target/Class/test, as `xcodebuild -only-testing:` takes it."""
        return f"{self.target}/{self.identifier}"

    @property
    def needed_retry(self) -> bool:
        """Whether the test passed in the end although one of its tries failed."""
        return self.result == "Passed" and bool(self.messages)


@dataclass(frozen=True)
class TestReport:
    """Every test of a bundle, and the failures that belong to no test, such as an app that never started."""

    __test__ = False  # Keeps pytest from collecting it.

    cases: tuple[TestCase, ...]
    outside: tuple[str, ...]
    result: str

    def count(self, result: str) -> int:
        """How many tests ended this way."""
        return sum(case.result == result for case in self.cases)

    def problems(self, required: tuple[str, ...] = ()) -> list[str]:
        """Why this run does not count as passed, or an empty list."""
        found: list[str] = [f"outside a test: {message}" for message in self.outside]
        failed: int = self.count(FAILED)
        if failed:
            found.append(f"{failed} of {len(self.cases)} tests failed")
        if len(self.cases) == self.count(SKIPPED):
            found.append("no test ran" + (f", {len(self.cases)} were skipped" if self.cases else ""))
        ran: set[str] = {_plain(case.path) for case in self.cases if case.result != SKIPPED}
        found += [f"{test} did not run" for test in required if _plain(test) not in ran]
        if self.result == FAILED and not found:
            found.append("Xcode says the run failed, but names no test")
        return found


def read_tests(path: Path) -> TestReport:
    """The tests in a result bundle, or in a file with the output of `xcresulttool get test-results tests`."""
    document: Mapping[str, object] = as_object(test_results(path, "tests"), "the test results")
    if "testNodes" not in document:
        raise InputError(f'{path} has no "testNodes": it is not the output of `xcresulttool get test-results tests`')
    roots: list[Mapping[str, object]] = [as_object(node, "a test node") for node in as_list(document["testNodes"], "testNodes")]
    cases: list[TestCase] = []
    outside: list[str] = []
    for root in roots:
        _collect(root, "", cases, outside)
    results: set[object] = {root.get("result") for root in roots}
    return TestReport(tuple(cases), tuple(outside), FAILED if FAILED in results else "Passed")


def _collect(node: Mapping[str, object], target: str, cases: list[TestCase], outside: list[str]) -> None:
    """Walks down to the tests. Suites can be nested to any depth."""
    kind: str = text_of(node, "nodeType", "a test node")
    if kind == "Test Case":
        cases.append(_test_case(node, target))
        return
    if kind == "Failure Message":
        outside.append(_message(node))
        return
    inside: str = text_of(node, "name", kind) if kind.endswith("test bundle") else target
    for child in _children(node):
        _collect(child, inside, cases, outside)


def _test_case(node: Mapping[str, object], target: str) -> TestCase:
    name: str = text_of(node, "name", "a test case")
    where: str = f"the test {name}"
    result: str = text_of(node, "result", where)
    # Xcode 26 gives the reason of a skipped test as a failure message.
    messages: Iterator[str] = iter(()) if result == SKIPPED else _failure_messages(node)
    return TestCase(
        target=target,
        identifier=text_of(node, "nodeIdentifier", where),
        name=name,
        result=result,
        seconds=_seconds(node, name),
        messages=tuple(dict.fromkeys(messages)),
    )


def _seconds(node: Mapping[str, object], name: str) -> float:
    """How long the test took. Xcode 16 writes only text for people, such as "1m 5s"."""
    if "durationInSeconds" in node:
        return number_of(node["durationInSeconds"], f"the duration of {name}")
    parts: list[tuple[str, str]] = DURATION_PART.findall(str(node.get("duration", "")))
    return sum(float(number.replace(",", ".")) * SECONDS_IN[unit] for number, unit in parts)


def _failure_messages(node: Mapping[str, object]) -> Iterator[str]:
    """The failure messages below a test. With retries or arguments they are below each try, not directly below the test."""
    for child in _children(node):
        skipped: bool = child.get("result") == SKIPPED
        if child.get("nodeType") == "Failure Message" and not skipped:
            yield _message(child)
        elif not skipped:
            yield from _failure_messages(child)


def _message(node: Mapping[str, object]) -> str:
    """The text of a failure with its file and line. Up to Xcode 26 the text starts with them, from Xcode 27 they are a field."""
    text: str = text_of(node, "name", "a failure message")
    place: object = node.get("sourceLocation")
    if not isinstance(place, dict):
        return text
    file: str = Path(str(place.get("filePath", ""))).name
    prefix: str = f"{file}:{place.get('lineNumber', '?')}: "
    return text if not file or text.startswith(prefix) else prefix + text


def _children(node: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    for child in as_list(node.get("children", []), "children"):
        yield as_object(child, "a test node")


def _plain(path: str) -> str:
    """A test path without the brackets that Xcode shows and people leave out."""
    return path.removesuffix("()")
