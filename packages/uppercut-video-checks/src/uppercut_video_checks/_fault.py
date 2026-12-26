from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

Ranges = Iterable[tuple[float, float]]


class Fault(NamedTuple):
    """One fault: where it starts, in seconds, and what was measured there."""

    time: float
    text: str


def within(start: float, end: float, ranges: Ranges, slack: float = 0.05) -> bool:
    """True when start-end lies inside one of the ranges."""
    return any(start >= a - slack and end <= b + slack for a, b in ranges)


def near(time: float, times: Iterable[float], slack: float) -> bool:
    return any(abs(t - time) <= slack for t in times)
