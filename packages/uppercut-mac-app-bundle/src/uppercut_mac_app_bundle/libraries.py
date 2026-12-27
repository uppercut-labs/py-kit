"""Copy the libraries a program links into the app, and point the program at the copies."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .errors import BundleError
from .macho import MachO, read_macho
from .tools import edit_links

INSIDE: Final[str] = "@executable_path/../Frameworks/"
_SYSTEM: Final[tuple[str, ...]] = ("/usr/lib/", "/System/Library/")


@dataclass(frozen=True)
class BundledLibrary:
    """A library that was copied, and where it came from, so that its licence can go along."""

    name: str
    source: Path


@dataclass(frozen=True)
class _Pending:
    original: Path
    copy: Path
    search_paths: tuple[Path, ...]


def is_system(link: str) -> bool:
    """Whether macOS itself brings this library. Those are not files on newer versions, so it goes by the path."""
    return link.startswith(_SYSTEM)


def bundle_libraries(
    programs: Sequence[tuple[Path, Path]], frameworks: Path, extra_folders: Sequence[Path] = ()
) -> tuple[BundledLibrary, ...]:
    """Copy every library that is not part of macOS, with the ones those need in turn.

    `programs` holds each built program with its copy in the app. `extra_folders` are searched last.
    """
    main: Path = programs[0][0]
    names: dict[Path, str] = {}
    pending: list[_Pending] = [_Pending(original, copy, ()) for original, copy in programs]
    while pending:
        item: _Pending = pending.pop(0)
        macho: MachO | None = read_macho(item.original)
        if macho is None:
            continue
        own: tuple[Path, ...] = tuple(
            _expand(path, item.original, main) for path in macho.search_paths if not is_system(path)
        )
        folders: tuple[Path, ...] = (*own, *item.search_paths, *extra_folders)
        edits: list[str] = []
        if item.copy.parent == frameworks:
            edits += ["-id", INSIDE + item.copy.name]
        for link in macho.libraries:
            if is_system(link) or link.startswith(INSIDE):
                continue
            found: Path | None = _find(link, item.original, main, folders)
            if found is None:
                if link in macho.optional_libraries or _is_swift_of_the_system(link, macho):
                    continue
                raise BundleError(f"{item.original} links {link}, which cannot be found")
            if ".framework/" in link:
                raise BundleError(
                    f"{item.original} links {link}. A framework has to be copied by the build that made it"
                )
            name: str = _place(found, link, names, frameworks, pending, folders)
            edits += ["-change", link, INSIDE + name]
        for path in macho.search_paths:
            if path.startswith("/") and not is_system(path + "/"):
                edits += ["-delete_rpath", path]  # a folder of the machine that built it
        if edits:
            edit_links(item.copy, *edits)
    return tuple(BundledLibrary(name, source) for source, name in names.items())


def _place(
    found: Path, link: str, names: dict[Path, str], frameworks: Path, pending: list[_Pending], folders: tuple[Path, ...]
) -> str:
    """The library's name in the app. It is copied and put in line the first time it is met."""
    if found in names:
        return names[found]
    name: str = link.rsplit("/", 1)[-1]
    copy: Path = frameworks / name
    for other, taken in names.items():
        if taken == name:
            if other.read_bytes() != found.read_bytes():
                raise BundleError(f"two different libraries are called {name}: {other} and {found}")
            return name
    frameworks.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(found, copy)
    copy.chmod(0o755)
    names[found] = name
    pending.append(_Pending(found, copy, folders))
    return name


def _expand(path: str, loader: Path, main: Path) -> Path:
    for token, folder in (("@loader_path", loader.parent), ("@executable_path", main.parent)):
        if path == token or path.startswith(token + "/"):
            return folder / path[len(token) :].lstrip("/")
    return Path(path)


def _find(link: str, loader: Path, main: Path, folders: Sequence[Path]) -> Path | None:
    if link.startswith("@rpath/"):
        candidates: list[Path] = [folder / link[len("@rpath/") :] for folder in folders]
    else:
        candidates = [_expand(link, loader, main)]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def _is_swift_of_the_system(link: str, macho: MachO) -> bool:
    """Swift programs name their own libraries this way, and macOS brings them without a file to look at."""
    return link.startswith("@rpath/libswift") and "/usr/lib/swift" in macho.search_paths
