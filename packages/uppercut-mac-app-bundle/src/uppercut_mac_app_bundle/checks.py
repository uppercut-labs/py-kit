"""Look an app over without a Mac: what would stop it from starting on someone else's."""

from __future__ import annotations

import os
import plistlib
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

from .errors import BundleError
from .libraries import is_system
from .macho import MachO, read_macho, version_text

_NEEDED_KEYS: Final[tuple[str, ...]] = (
    "CFBundleExecutable",
    "CFBundleIdentifier",
    "CFBundleShortVersionString",
    "CFBundleVersion",
    "LSMinimumSystemVersion",
)


def app_info(app: Path) -> Mapping[str, object]:
    """The app's Info.plist."""
    path: Path = app / "Contents" / "Info.plist"
    try:
        with path.open("rb") as file:
            info: object = plistlib.load(file)
    except FileNotFoundError as error:
        raise BundleError(f"{app} has no Contents/Info.plist, so it is not an app") from error
    except NotADirectoryError as error:
        raise BundleError(f"{app} is a file, not an app") from error
    except (plistlib.InvalidFileException, ExpatError, ValueError) as error:
        raise BundleError(f"{path} is damaged") from error
    if not isinstance(info, dict):
        raise BundleError(f"{path} holds no keys")
    return info


def check_app(app: Path, architectures: Sequence[str] = (), forbidden: Sequence[str] = ()) -> tuple[str, ...]:
    """What is wrong with the app, in one sentence each. Nothing when it is right.

    `architectures` are ones every program and library has to have. `forbidden` is text that none of the files may
    hold, such as your home folder, which compilers leave in the programs they build.
    """
    info: Mapping[str, object] = app_info(app)
    problems: list[str] = [f"Info.plist has no {key}" for key in _NEEDED_KEYS if not info.get(key)]
    if problems:
        return tuple(problems)
    contents: Path = app / "Contents"
    main: Path = contents / "MacOS" / str(info["CFBundleExecutable"])
    problems += _check_main(main)
    icon: object = info.get("CFBundleIconFile")
    if icon and not (contents / "Resources" / (str(icon) if str(icon).endswith(".icns") else f"{icon}.icns")).is_file():
        problems.append(f"the icon {icon} is not in Contents/Resources")
    main_macho: MachO | None = read_macho(main) if main.is_file() else None
    wanted: tuple[str, ...] = tuple(architectures) or (main_macho.architectures if main_macho else ())
    for path in _files(app):
        shown: str = str(path.relative_to(app))
        if path.is_symlink():
            if not _stays_inside(path, app):
                problems.append(f"{shown} is a link to {os.readlink(path)}, which is not in the app")
            continue
        macho: MachO | None = read_macho(path)
        if macho is not None:
            problems += [f"{shown} {problem}" for problem in _check_macho(app, path, macho, info, wanted)]
        if forbidden:
            data: bytes = path.read_bytes()
            problems += [f"{shown} holds the text {text}" for text in forbidden if text.encode("utf-8") in data]
    return tuple(problems)


def inner_links(app: Path, path: Path) -> tuple[Path, ...]:
    """The files of the app that the program or library at `path` links."""
    macho: MachO | None = read_macho(path) if path.is_file() else None
    if macho is None:
        return ()
    found: list[Path | None] = [_resolve(app, path, macho, link) for link in macho.libraries]
    return tuple(link for link in found if link is not None)


def _files(app: Path) -> list[Path]:
    return sorted(path for path in app.rglob("*") if path.is_symlink() or path.is_file())


def _check_main(main: Path) -> list[str]:
    if not main.is_file():
        return [f"the program {main.name} is not in Contents/MacOS"]
    if not os.access(main, os.X_OK):
        return [f"the program {main.name} cannot be run (its mode does not allow it)"]
    if read_macho(main) is None and main.read_bytes()[:2] != b"#!":
        return [f"the program {main.name} is neither a Mac program nor a script"]
    return []


def _check_macho(app: Path, path: Path, macho: MachO, info: Mapping[str, object], wanted: Sequence[str]) -> list[str]:
    problems: list[str] = []
    missing: list[str] = [name for name in wanted if name not in macho.architectures]
    if missing:
        problems.append(f"is {' and '.join(macho.architectures)}, without {' and '.join(missing)}")
    promised: tuple[int, ...] = tuple(int(part) for part in re.findall(r"\d+", str(info["LSMinimumSystemVersion"])))
    if macho.minimum_macos is not None and macho.minimum_macos > promised + (0,) * (3 - len(promised)):
        problems.append(
            f"needs macOS {version_text(macho.minimum_macos)}, but the app says {info['LSMinimumSystemVersion']}"
        )
    for link in macho.libraries:
        if is_system(link) or link in macho.optional_libraries or _resolve(app, path, macho, link) is not None:
            continue
        if link.startswith("@rpath/libswift") and "/usr/lib/swift" in macho.search_paths:
            continue  # part of macOS
        problems.append(f"links {link}, which is not in the app")
    return problems


def _resolve(app: Path, path: Path, macho: MachO, link: str) -> Path | None:
    """The file inside the app that `link` leads to when the app runs."""
    program: Path = app / "Contents" / "MacOS"

    def expand(text: str) -> Path | None:
        for token, folder in (("@loader_path", path.parent), ("@executable_path", program)):
            if text == token or text.startswith(token + "/"):
                return Path(os.path.normpath(folder / text[len(token) :].lstrip("/")))
        return None

    if link.startswith("@rpath/"):
        # A library is also looked for along the paths of the program that loads it.
        paths: list[str] = list(macho.search_paths)
        for other in sorted(program.iterdir()) if program.is_dir() else []:
            loader: MachO | None = read_macho(other) if other.is_file() else None
            paths += [text for text in loader.search_paths if text.startswith("@executable_path")] if loader else []
        candidates: list[Path | None] = [expand(f"{text}/{link[len('@rpath/') :]}") for text in paths]
    else:
        candidates = [expand(link)]
    root: Path = app.resolve()
    for candidate in candidates:
        if candidate is not None and candidate.is_file() and root in candidate.resolve().parents:
            return app / candidate.resolve().relative_to(root)
    return None


def _stays_inside(link: Path, app: Path) -> bool:
    return link.exists() and app.resolve() in link.resolve().parents and not os.path.isabs(os.readlink(link))
