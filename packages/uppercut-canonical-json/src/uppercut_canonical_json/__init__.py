"""One JSON text for a value, so that everyone who hashes or signs it gets the same bytes.

The rule is RFC 8785 (the JSON Canonicalization Scheme) with two extra refusals. The README of the
canonical-json package has it in full, and its cases file holds the texts and digests this module,
the TypeScript one and the Rust one must all give.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import Final

MAX_DEPTH: Final[int] = 100
"""Lists and dicts may be nested this deep."""

_LARGEST_WHOLE_NUMBER: Final[int] = 2**53 - 1
# From 1e21 up a number is written with an exponent, so no reader takes it for an exact integer.
_FIRST_EXPONENT_NUMBER: Final[float] = 1e21


class CanonicalJsonError(ValueError):
    """The value has no canonical text. `path` says where, such as `$.items[3].price`."""

    path: str

    def __init__(self, reason: str, path: str) -> None:
        super().__init__(f"{reason} at {path}")
        self.path = path


def canonical_json(value: object) -> str:
    """The canonical JSON text of a value. Raises CanonicalJsonError for anything that has none."""
    return _encode(value, "$", ())


def canonical_json_sha256(value: object) -> str:
    """SHA-256 of the canonical text's UTF-8 bytes, as 64 small-letter hex digits."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _encode(value: object, path: str, ancestors: tuple[int, ...]) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):  # Before int, because True is an int in Python.
        return "true" if value else "false"
    if isinstance(value, str):
        return _encode_string(value, path)
    if isinstance(value, int):
        return _encode_integer(value, path)
    if isinstance(value, float):
        return _encode_float(value, path)
    if not isinstance(value, (list, tuple, Mapping)):
        raise CanonicalJsonError(f"JSON has no form for {type(value).__name__}", path)
    if id(value) in ancestors:
        raise CanonicalJsonError("The value contains itself", path)
    if len(ancestors) >= MAX_DEPTH:
        raise CanonicalJsonError(f"Nested more than {MAX_DEPTH} deep", path)
    inner: tuple[int, ...] = (*ancestors, id(value))
    if isinstance(value, Mapping):
        return _encode_members(value, path, inner)
    return "[" + ",".join(_encode(entry, f"{path}[{index}]", inner) for index, entry in enumerate(value)) + "]"


def _encode_members(value: Mapping[object, object], path: str, ancestors: tuple[int, ...]) -> str:
    members: list[tuple[bytes, str]] = []
    for name, member in value.items():
        if not isinstance(name, str):
            raise CanonicalJsonError(f"A member name must be text, not {type(name).__name__}", path)
        member_path: str = f"{path}.{name}"
        text: str = f"{_encode_string(name, member_path)}:{_encode(member, member_path, ancestors)}"
        # Big-endian UTF-16 bytes compare the way UTF-16 units do. Python's own string order is by
        # code point, which puts U+E000 to U+FFFF before the characters beyond them.
        members.append((name.encode("utf-16-be"), text))
    members.sort(key=lambda entry: entry[0])
    return "{" + ",".join(text for _, text in members) + "}"


def _encode_string(value: str, path: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        # str(error) would put the text itself in the message.
        raise CanonicalJsonError("Text holds half of a surrogate pair", path) from error
    return json.dumps(value, ensure_ascii=False)


def _encode_integer(value: int, path: str) -> str:
    if abs(value) > _LARGEST_WHOLE_NUMBER:
        raise CanonicalJsonError(
            f"A whole number beyond {_LARGEST_WHOLE_NUMBER} is not exact; send it as a string", path
        )
    return int.__repr__(value)


def _encode_float(value: float, path: str) -> str:
    if not math.isfinite(value):
        raise CanonicalJsonError(f"{float.__repr__(value)} is not a JSON number", path)
    size: float = abs(value)
    if size < _FIRST_EXPONENT_NUMBER and size.is_integer():
        return _encode_integer(int(value), path)
    return ("-" if value < 0 else "") + _ecmascript_text(size)


def _ecmascript_text(value: float) -> str:
    """How JavaScript writes a positive number. Both languages pick the same shortest digits; only the layout differs."""
    mantissa, _, exponent_text = float.__repr__(value).partition("e")
    whole, _, fraction = mantissa.partition(".")
    # The number is 0.DIGITS times ten to the power of `point`.
    unpadded: str = (whole + fraction).lstrip("0")
    point: int = len(whole) + int(exponent_text or "0") - (len(whole + fraction) - len(unpadded))
    digits: str = unpadded.rstrip("0")
    if 0 < point <= 21:
        if len(digits) <= point:
            return digits.ljust(point, "0")
        return f"{digits[:point]}.{digits[point:]}"
    if -6 < point <= 0:
        return f"0.{'0' * -point}{digits}"
    exponent: int = point - 1
    tail: str = f".{digits[1:]}" if len(digits) > 1 else ""
    return f"{digits[0]}{tail}e{'+' if exponent > 0 else '-'}{abs(exponent)}"
