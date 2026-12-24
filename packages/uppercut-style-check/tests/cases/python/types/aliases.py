from __future__ import annotations

import json
import re
import stat
import tomllib
import typing as t
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Final, Generic, Literal, NewType, Optional, ParamSpec, TypeAlias, TypeVar, Union, cast

RETRIES = 3  # expect: PY003
TIMEOUT: float = 2.5  # expect: PY003
WIDTH: Final = 40  # expect: PY003
HEIGHT: Final[int] = 20
MODE: "Final[int]" = stat.S_IRUSR | stat.S_IWUSR
_WORD: t.Final[re.Pattern[str]] = re.compile(r"\w+")
try:
    HAS_COLOR: bool = bool(HEIGHT)
except ValueError:
    HAS_COLOR = False
LEVEL: int = 1


def raise_level() -> None:
    global LEVEL
    LEVEL = 2


class Saved:
    """A saved record."""


class Rejected:
    """A refused record."""


SaveResult = Saved | Rejected  # expect: PY007
MaybeName = Optional[str]  # expect: PY007
Source = Union[str, bytes]  # expect: PY007
Outcome: TypeAlias = Saved | Rejected
Rows = dict[str, int]  # expect: PY001
Mode: TypeAlias = Literal["r", "w"]

UserId = str  # expect: PY010
OrderId: TypeAlias = int  # expect: PY010
# Seconds since the clip started, never negative.
ClipTime: TypeAlias = float
SessionId = NewType("SessionId", str)  # expect: PY010
Slug = NewType("Slug", str)


def slug(text: str) -> Slug:
    if not _WORD.fullmatch(text):
        raise ValueError(text)
    return Slug(text)


def loose(value: Any) -> None:  # expect: PY011
    print(value)


def looser(value: "dict[str, Any]") -> None:  # expect: PY011
    print(value)


def forwards(*args: Any, **kwargs: Any) -> None:
    print(*args, **kwargs)


def keeps(**kwargs: Any) -> None:  # expect: PY011
    print(kwargs)


def decode(text: str) -> dict[str, int]:
    raw: object = json.loads(text)
    table: dict[str, object] = tomllib.loads(text)
    rows: list[str] = json.loads(text)  # expect: PY011
    wide: Rows = cast(Rows, json.loads(text))  # expect: PY011
    print(raw, table, rows, wide)
    return json.loads(text)  # expect: PY011


def on_done(callback: Callable) -> None:  # expect: PY016
    callback()


def on_any(callback: Callable[..., Any]) -> None:  # expect: PY016
    callback()


def on_text(callback: Callable[[str], Awaitable[None]], other: Callable[..., int]) -> None:
    print(callback, other, isinstance(callback, Callable))


T = TypeVar("T")
P = ParamSpec("P")


def show(value: T) -> None:  # expect: PY018
    print(value)


def first(values: Sequence[T]) -> T:
    return values[0]


def clear(values: list[T]) -> None:
    values.clear()


def timed(call: Callable[P, T]) -> Callable[P, T]:
    def inner(*args: P.args, **kwargs: P.kwargs) -> T:
        return call(*args, **kwargs)

    return inner


class Box(Generic[T]):
    def put(self, value: T) -> None:
        print(value)
