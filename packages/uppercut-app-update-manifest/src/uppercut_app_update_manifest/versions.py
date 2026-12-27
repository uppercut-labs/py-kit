"""Which of two versions is newer: Semantic Versioning 2.0.0, with at most nine digits in each number."""

import re
from itertools import zip_longest
from typing import Final, TypeAlias

_NUMBER: Final[str] = r"(0|[1-9][0-9]{0,8})"
_PRE_RELEASE: Final[str] = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
_BUILD: Final[str] = r"[0-9A-Za-z-]+"
_VERSION: Final[re.Pattern[str]] = re.compile(
    rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-({_PRE_RELEASE}(?:\.{_PRE_RELEASE})*))?(?:\+{_BUILD}(?:\.{_BUILD})*)?"
)
_SYSTEM: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,6}(\.[0-9]{1,6}){0,3}")
_SYSTEM_PART: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,9}")
_LONGEST: Final[int] = 128


def is_version(value: str) -> bool:
    """`1.2.3`, `1.2.3-beta.2` or either with `+build`. No spaces, no leading zeros, no `v`."""
    return len(value) <= _LONGEST and _VERSION.fullmatch(value) is not None


def compare_versions(left: str, right: str) -> int:
    """-1, 0 or 1. `+build` does not count. Raises ValueError when either is not a version."""
    return _sign_of(_order(left), _order(right))


def _system_numbers(system: str) -> list[int]:
    return [int(part) if _SYSTEM_PART.fullmatch(part) else 0 for part in system.split(".")]


def is_system(value: str) -> bool:
    return _SYSTEM.fullmatch(value) is not None


def compare_systems(left: str, right: str) -> int:
    """Dotted numbers of any count, such as an Android API level or a Windows build.

    A part that is no number counts as 0, so `6.8.0-45-generic` is 6.8.0.
    """
    pairs: list[tuple[int, int]] = list(
        zip_longest(_system_numbers(left), _system_numbers(right), fillvalue=0)
    )
    return _sign_of([ours for ours, _ in pairs], [theirs for _, theirs in pairs])


# A version as a list that Python puts in the right order: the three numbers, whether it is a release, and the parts of
# the pre-release, where a number comes before a word.
_Order: TypeAlias = tuple[int, int, int, bool, list[tuple[bool, int, str]]]


def _order(version: str) -> _Order:
    match: re.Match[str] | None = _VERSION.fullmatch(version) if len(version) <= _LONGEST else None
    if match is None:
        raise ValueError(f"not a version: {version}")
    pre_release: str = match[4] or ""
    parts: list[tuple[bool, int, str]] = [
        (False, int(part), "") if part.isdigit() else (True, 0, part)
        for part in pre_release.split(".")
        if part
    ]
    return (int(match[1]), int(match[2]), int(match[3]), not parts, parts)


def _sign_of(left: _Order | list[int], right: _Order | list[int]) -> int:
    if left == right:
        return 0
    # Both are always of one kind, and tuples and lists each compare from the front.
    return -1 if tuple(left) < tuple(right) else 1
