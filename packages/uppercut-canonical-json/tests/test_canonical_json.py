"""The shared cases, a second RFC 8785 library as referee, and the values only Python has."""

from __future__ import annotations

import hashlib
import json
import struct
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Final, TypedDict, cast

import pytest
import rfc8785

from uppercut_canonical_json import CanonicalJsonError, canonical_json, canonical_json_sha256


class AcceptedCase(TypedDict):
    name: str
    json: str
    canonical: str
    sha256: str


class RefusedCase(TypedDict):
    name: str
    json: str


class NumberCase(TypedDict):
    bits: str
    canonical: str


class RefusedNumberCase(TypedDict):
    bits: str
    value: str


class SharedCases(TypedDict):
    accepted: list[AcceptedCase]
    refused: list[RefusedCase]
    numbers: list[NumberCase]
    refusedNumbers: list[RefusedNumberCase]


CASES_FILE: Final[Path] = Path(__file__).parent / "cases" / "canonical-json.json"
# The file is this package's own; test_every_group_has_cases checks that no group is missing or empty.
CASES: Final[SharedCases] = cast(SharedCases, json.loads(CASES_FILE.read_text(encoding="utf-8")))


def double_from_bits(bits: str) -> float:
    number: float = struct.unpack(">d", bytes.fromhex(bits))[0]
    return number


def test_every_group_has_cases() -> None:
    assert CASES["accepted"] and CASES["refused"] and CASES["numbers"] and CASES["refusedNumbers"]


@pytest.mark.parametrize("case", CASES["accepted"], ids=lambda case: case["name"])
def test_accepted(case: AcceptedCase) -> None:
    value: object = json.loads(case["json"])
    assert canonical_json(value) == case["canonical"]
    assert canonical_json_sha256(value) == case["sha256"]
    assert canonical_json(json.loads(case["canonical"])) == case["canonical"]


@pytest.mark.parametrize("case", CASES["accepted"], ids=lambda case: case["name"])
def test_another_rfc_8785_library_agrees(case: AcceptedCase) -> None:
    text: bytes = rfc8785.dumps(json.loads(case["json"]))
    assert text.decode("utf-8") == case["canonical"]
    assert hashlib.sha256(text).hexdigest() == case["sha256"]


@pytest.mark.parametrize("case", CASES["refused"], ids=lambda case: case["name"])
def test_refused(case: RefusedCase) -> None:
    with pytest.raises(CanonicalJsonError):
        canonical_json(json.loads(case["json"]))


@pytest.mark.parametrize("case", CASES["numbers"], ids=lambda case: case["bits"])
def test_doubles(case: NumberCase) -> None:
    assert canonical_json(double_from_bits(case["bits"])) == case["canonical"]


@pytest.mark.parametrize("case", CASES["refusedNumbers"], ids=lambda case: case["bits"])
def test_refused_doubles(case: RefusedNumberCase) -> None:
    with pytest.raises(CanonicalJsonError):
        canonical_json(double_from_bits(case["bits"]))


class Label(str):
    """A str subclass, the way a str Enum is one."""


@pytest.mark.parametrize(
    ("value", "path"),
    [
        ({"a": {1: "one"}}, "$.a"),
        ([{"b": b"bytes"}], "$[0].b"),
        ({"at": datetime(2026, 1, 1, tzinfo=timezone.utc)}, "$.at"),
        ({"tags": {"a", "b"}}, "$.tags"),
        ({"price": float("nan")}, "$.price"),
        ({"id": -(2**53)}, "$.id"),
        ({"id": 10**30}, "$.id"),
    ],
)
def test_values_only_python_has_are_refused_with_their_place(value: object, path: str) -> None:
    with pytest.raises(CanonicalJsonError) as caught:
        canonical_json(value)
    assert caught.value.path == path


def test_a_value_that_contains_itself_is_refused() -> None:
    circular: list[object] = []
    circular.append(circular)
    with pytest.raises(CanonicalJsonError, match="contains itself"):
        canonical_json(circular)


def test_tuples_mappings_and_str_subclasses_are_written_as_json_would() -> None:
    shared: dict[str, int] = {"z": 1}
    value: object = {"b": (1, shared, shared), "a": MappingProxyType({"k": Label("v")}), "c": True}
    assert canonical_json(value) == '{"a":{"k":"v"},"b":[1,{"z":1},{"z":1}],"c":true}'


def test_the_message_does_not_hold_the_value() -> None:
    with pytest.raises(CanonicalJsonError) as caught:
        canonical_json({"note": "private \ud800"})
    assert str(caught.value) == "Text holds half of a surrogate pair at $.note"
