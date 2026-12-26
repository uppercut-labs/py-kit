"""Which machine a job runs on, as far as the workflow file says."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from .document import Mapping, Scalar, Sequence, Value

# standard: GitHub's own machine, free in a public repository. larger: billed everywhere.
# unknown: a label or an expression that this file does not settle.
RunnerKind: TypeAlias = Literal["standard", "larger", "self-hosted", "unknown"]

# https://docs.github.com/en/actions/reference/runners/github-hosted-runners, read on December 26, 2026. Older numbers
# stay in the pattern: a job on a retired image fails, but it is still GitHub's.
STANDARD: Final[re.Pattern[str]] = re.compile(
    r"ubuntu-(?:latest|slim|\d\d\.\d\d(?:-arm)?)"
    r"|windows-(?:latest|\d{4}(?:-vs\d{4})?|11(?:-vs\d{4})?-arm)"
    r"|macos-(?:latest|\d+(?:-intel)?)"
    r"|xcode-\d+",
    re.IGNORECASE,
)
LARGER: Final[re.Pattern[str]] = re.compile(r".*-x?large|.*\b\d+-?cores?\b.*", re.IGNORECASE)
MATRIX: Final[re.Pattern[str]] = re.compile(r"\$\{\{\s*matrix\.([\w.-]+)\s*\}\}")


@dataclass(frozen=True)
class Runner:
    kind: RunnerKind
    # What the file says: a label, several labels or an expression.
    label: str
    line: int


def find_runners(job: Mapping) -> tuple[Runner, ...]:
    """Every runner that a job can land on, one for each matrix value that names one."""
    runs_on: Value | None = job.get("runs-on")
    if runs_on is None:
        return ()
    if isinstance(runs_on, Mapping):
        return _from_group(runs_on)
    return tuple(_classify(labels, runs_on.line) for labels in _resolve(runs_on, job))


def _from_group(runs_on: Mapping) -> tuple[Runner, ...]:
    """`runs-on: {group: ..., labels: ...}`. Only a self-hosted label settles what the group holds."""
    labels: Value | None = runs_on.get("labels")
    words: tuple[str, ...] = _words(labels) if labels is not None else ()
    if "self-hosted" in (word.lower() for word in words):
        return (Runner("self-hosted", " ".join(words), runs_on.line),)
    group: Value | None = runs_on.get("group")
    name: str = group.text if isinstance(group, Scalar) else "?"
    return (Runner("unknown", f"the runner group {name}", runs_on.line),)


def _resolve(value: Value, job: Mapping) -> tuple[tuple[str, ...], ...]:
    """The label sets that `runs-on` stands for, with a matrix expression replaced by each of its values."""
    if not isinstance(value, Scalar):
        return (_words(value),)
    expression: re.Match[str] | None = MATRIX.fullmatch(value.text.strip())
    if expression is None:
        return ((value.text.strip(),),)
    found: tuple[Value, ...] = _matrix_values(job, expression.group(1).split("."))
    return tuple(dict.fromkeys(_words(item) for item in found)) or ((value.text.strip(),),)


def _matrix_values(job: Mapping, path: list[str]) -> tuple[Value, ...]:
    strategy: Value | None = job.get("strategy")
    matrix: Value | None = strategy.get("matrix") if isinstance(strategy, Mapping) else None
    if not isinstance(matrix, Mapping):
        return ()
    axis: Value | None = matrix.get(path[0])
    starts: list[Value] = list(axis.items) if isinstance(axis, Sequence) else [axis] if axis is not None else []
    include: Value | None = matrix.get("include")
    for entry in include.items if isinstance(include, Sequence) else ():
        value: Value | None = entry.get(path[0]) if isinstance(entry, Mapping) else None
        if value is not None:
            starts.append(value)
    ends: list[Value] = []
    for start in starts:
        end: Value | None = start
        for name in path[1:]:
            end = end.get(name) if isinstance(end, Mapping) else None
        if end is not None:
            ends.append(end)
    return tuple(ends)


def _words(value: Value) -> tuple[str, ...]:
    if isinstance(value, Scalar):
        return (value.text.strip(),)
    if isinstance(value, Sequence):
        return tuple(word for item in value.items for word in _words(item))
    return ("?",)


def _classify(labels: tuple[str, ...], line: int) -> Runner:
    label: str = " ".join(labels)
    if any(word.lower() == "self-hosted" for word in labels):
        return Runner("self-hosted", label, line)
    if any("${{" not in word and LARGER.fullmatch(word) for word in labels):
        return Runner("larger", label, line)
    if labels and all(STANDARD.fullmatch(word) for word in labels):
        return Runner("standard", label, line)
    return Runner("unknown", label, line)
