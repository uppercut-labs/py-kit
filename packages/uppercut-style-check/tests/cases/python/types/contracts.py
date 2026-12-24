from __future__ import annotations

import enum
import threading
from collections import namedtuple
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, TypeVar

Point = namedtuple("Point", "x y")


class Phase(enum.Enum):
    LIVE = "live"
    DONE = "done"


def untyped(first, second: int, *rest) -> None:  # expect: PY001
    print(first, second, rest)


def no_result(count: int):  # expect: PY001
    return count


def bindings(names: list[str]) -> int:
    total = 0  # expect: PY001
    total = total + 1
    label: str
    label = "ready"
    names = [name.strip() for name in names]
    for index, name in enumerate(names):
        total += index + len(name)
    first, *others = names
    _ = others
    with Path("a.txt").open(encoding="utf-8") as handle:
        text = handle.read()  # expect: PY001
    if (size := len(text)) > 3:
        total += size
    try:
        import json
    except ImportError:
        json = None
    kinds = int | str
    return total + len(first) + len(label) + isinstance(json, kinds)


def shared() -> None:
    global _counter
    _counter = 2


_counter: int = 1


class Player:
    speed = 3  # expect: PY001
    lives: int = 3

    def __init__(self, name: str) -> None:
        self.name = name  # expect: PY001
        self.score: int = 0
        self.lives = 2
        self.speed = 4

    def rename(self, name: str) -> None:
        self.name = name

    renamed = rename


class Boss(Player):
    def __init__(self) -> None:
        super().__init__("boss")
        self.score = 9
        self.armour = 5  # expect: PY001


class LoadError(ValueError):
    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        self.args = (str(path),)
        self.path = path  # expect: PY001


class Worker(threading.Thread):
    quiet = True

    def __init__(self) -> None:
        super().__init__()
        self.daemon = True


class Pair(NamedTuple):
    left: int
    right: int


@dataclass(frozen=True)
class Report:
    names: tuple[str, ...]
    lines: list[str]  # expect: PY004
    extra: dict[str, int] | None = None  # expect: PY004
    _cache: dict[str, int] = field(default_factory=dict)


@dataclass
class Tile:  # review: PY004
    label: str
    width: int


@dataclass
class Cursor:
    offset: int = 0


def advance(cursor: Cursor) -> None:
    cursor.offset += 1


Kind = TypeVar("Kind")
