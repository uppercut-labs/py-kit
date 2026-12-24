"""How names read: their case, their acronyms and whether a yes-or-no name sounds like one."""

from __future__ import annotations

import re
from typing import Final

PASCAL: Final[re.Pattern[str]] = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")
CAMEL: Final[re.Pattern[str]] = re.compile(r"^[_$]*[a-z][A-Za-z0-9]*$|^[_$]+$")
SNAKE: Final[re.Pattern[str]] = re.compile(r"^_*[a-z][a-z0-9]*(?:_[a-z0-9]+)*_*$|^_+$")
UPPER: Final[re.Pattern[str]] = re.compile(r"^_*[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
KEBAB_FILE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:\.[a-z0-9]+(?:-[a-z0-9]+)*)*$")

_ACRONYM: Final[re.Pattern[str]] = re.compile(r"[A-Z]{3,}|[A-Z]{2,}(?=$|[0-9_])")
_FLAG_FIRST: Final[frozenset[str]] = frozenset(
    "is has have can should was were will did does do are needs wants allow allows use uses include includes require requires "
    "contain contains accept accepts show shows hide hides enable enables disable disables support supports keep keeps "
    "exceeds matches equals owns exists any all no must in at on over under not only wait force skip strict".split()
)
_FLAG_LAST: Final[frozenset[str]] = frozenset(
    "on off open active alive visible ready done valid dirty empty full idle busy live dead solid enough available pending "
    "present running finished complete ok online offline optional checked mounted strict recursive verbose quiet dry force "
    "equal public private exact required allowed external internal multiple success held hit sent found kept lost won shown "
    "exists".split()
)


def words_of(name: str) -> list[str]:
    """The lowercase words of a camelCase, PascalCase, snake_case or UPPER_SNAKE name."""
    spaced: str = re.sub(r"([a-z0-9])([A-Z])|([A-Z]+)([A-Z][a-z])", r"\1\3_\2\4", name)
    return [word.lower() for word in spaced.split("_") if word]


def reads_as_predicate(name: str) -> bool:
    """Whether a boolean's name reads as a statement or a question, such as is_ready or connected."""
    words: list[str] = words_of(name)
    if not words:
        return True
    return (
        words[0] in _FLAG_FIRST
        or bool({"is", "has", "can", "should", "was", "did"}.intersection(words[1:]))
        or words[-1] in _FLAG_LAST
        or re.search(r"(?:ed|en|able|ible|ing|ful)$", words[-1]) is not None
    )


def has_shouted_acronym(name: str) -> bool:
    """Whether an acronym is written in capitals inside a camelCase or PascalCase name, such as parseJSON."""
    return UPPER.match(name) is None and _ACRONYM.search(name) is not None and name != "toJSON"


def upper_snake(name: str) -> str:
    """VideoMode becomes VIDEO_MODE."""
    return "_".join(words_of(name)).upper()


def category_name(name: str, *, interfaces: bool = True) -> str | None:
    """What is wrong with a type name that states its declaration category, or None."""
    if re.search(r"[a-z0-9]Impl$", name):
        return f"name what sets {name} apart instead of ending it with Impl"
    if interfaces and re.match(r"^I[A-Z][a-z]", name):
        return f"drop the I prefix from {name}"
    return None


def vague_owner(name: str) -> str | None:
    """A note for a class name that groups helpers instead of naming an owner, or None."""
    match: re.Match[str] | None = re.search(r"[a-z0-9](Manager|Helper|Helpers|Utils|Util)$", name)
    return None if match is None else f"{name}: confirm it owns state or a lifetime, not only a group of functions"


SILO_FOLDERS: Final[frozenset[str]] = frozenset({"helpers", "managers", "models", "utils", "util", "services"})


def silo_folder(path: str) -> str | None:
    """The first global bucket folder in a path, such as utils, or None."""
    folders: list[str] = path.split("/")[:-1]
    for index, folder in enumerate(folders):
        if folder.lower() in SILO_FOLDERS:
            return "/".join(folders[: index + 1])
    return None
