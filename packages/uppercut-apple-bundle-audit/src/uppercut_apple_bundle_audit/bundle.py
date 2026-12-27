"""Opens an app, wherever it is, and lists the bundles, programs and libraries inside it."""

from __future__ import annotations

import plistlib
import re
import stat
import tempfile
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Final
from xml.parsers.expat import ExpatError

from .macho import MachOError, Slice, is_macho, read_macho

KINDS: Final[Mapping[str, str]] = {".app": "app", ".appex": "extension", ".xpc": "service", ".framework": "framework"}
WHOLE_APPS: Final[frozenset[str]] = frozenset({"app", "extension", "service"})
APP_FOLDERS: Final[tuple[str, ...]] = ("Payload", "Products/Applications", ".")
PLIST_IN_CMS: Final[re.Pattern[bytes]] = re.compile(rb"<\?xml.*?</plist>", re.DOTALL)


class BundleError(ValueError):
    """There is no app here, or a file in it cannot be read."""


@dataclass(frozen=True)
class Profile:
    """The provisioning profile in an app."""

    name: str
    expires: datetime
    entitlements: Mapping[str, object]


@dataclass(frozen=True)
class Item:
    """A bundle, program or library. `path` is its place in the app, and "." is the app itself."""

    path: str
    kind: str
    folder: Path
    info: Mapping[str, object] | None
    binary: Path | None
    slices: tuple[Slice, ...]
    privacy: Mapping[str, object] | None
    profile: Profile | None

    @property
    def is_whole(self) -> bool:
        """Whether it is an app, an extension or a service, and so has to have an Info.plist and a program."""
        return self.kind in WHOLE_APPS

    @property
    def entitlements(self) -> Mapping[str, object]:
        """What the program may do. Xcode writes the same for every architecture."""
        return self.slices[0].entitlements if self.slices else {}


@contextmanager
def opened(path: Path) -> Iterator[Path]:
    """The app's folder: `path` itself, or the one app in an .ipa, a .zip, an .xcarchive or a folder."""
    if path.is_dir():
        yield path if path.suffix in KINDS else _only_app(path)
        return
    if not path.is_file():
        raise BundleError(f"there is nothing at {path}")
    with tempfile.TemporaryDirectory(prefix="apple-bundle-audit-") as scratch:
        try:
            with zipfile.ZipFile(path) as archive:
                _unpack(archive, Path(scratch))
        except (zipfile.BadZipFile, EOFError, OSError) as error:
            raise BundleError(f"{path} is no whole .ipa or .zip: {error}") from error
        yield _only_app(Path(scratch))


def _only_app(folder: Path) -> Path:
    for place in APP_FOLDERS:
        found: list[Path] = sorted((folder / place).glob("*.app")) if (folder / place).is_dir() else []
        if len(found) == 1:
            return found[0]
        if found:
            raise BundleError(f"{len(found)} apps are in there, give one of them: {', '.join(app.name for app in found)}")
    raise BundleError("there is no .app in it")


def _unpack(archive: zipfile.ZipFile, target: Path) -> None:
    """Unpacks with the links kept. zipfile writes a link as a small text file, and a Mac framework is full of them."""
    links: list[tuple[Path, str]] = []
    for entry in archive.infolist():
        if PurePosixPath(entry.filename).parts[:1] == ("__MACOSX",):
            continue
        written: Path = Path(archive.extract(entry, target))
        if stat.S_ISLNK(entry.external_attr >> 16):
            links.append((written, written.read_text(encoding="utf-8")))
    for place, points_to in links:
        place.unlink()
        if not (place.parent / points_to).resolve().is_relative_to(target.resolve()):
            raise BundleError(f"a link points outside the archive: {place.relative_to(target)}")
        place.symlink_to(points_to)


def read_items(app: Path) -> list[Item]:
    """The app and everything in it that is a bundle or a Mach-O file. The app comes first."""
    items: list[Item] = [_bundle_item(app, app)]
    mains: set[Path] = {item.binary for item in items if item.binary is not None}
    loose: list[Path] = []
    for file in files_in(app):
        if file.is_dir():
            if file.suffix in KINDS:
                item: Item = _bundle_item(app, file)
                items.append(item)
                mains |= {item.binary} if item.binary is not None else set()
        else:
            loose.append(file)
    for file in loose:
        with file.open("rb") as stream:
            start: bytes = stream.read(8)
        if is_macho(start) and file.resolve() not in mains:
            slices: tuple[Slice, ...] = _slices(app, file)
            items.append(Item(_place(app, file), slices[0].kind, file.parent, None, file, slices, None, None))
    return items


def files_in(app: Path) -> Iterator[Path]:
    """Every file and folder below the app, without following links."""
    for entry in sorted(app.iterdir()):
        if entry.is_symlink():
            continue
        yield entry
        if entry.is_dir():
            yield from files_in(entry)


def _bundle_item(app: Path, folder: Path) -> Item:
    kind: str = KINDS.get(folder.suffix, "app")
    resources: Path = folder
    info: Mapping[str, object] | None = None
    for place in _homes(folder):
        if (place / "Info.plist").is_file():
            resources = place / "Resources" if place.name == "Contents" else place
            info = read_plist(app, place / "Info.plist")
            break
    binary: Path | None = _main_binary(folder, info)
    profile: Path | None = next((file for file in (folder / "embedded.mobileprovision", folder / "Contents/embedded.provisionprofile") if file.is_file()), None)
    privacy: Path = resources / "PrivacyInfo.xcprivacy"
    return Item(
        path=_place(app, folder),
        kind=kind,
        folder=folder,
        info=info,
        binary=binary,
        slices=_slices(app, binary) if binary is not None else (),
        privacy=read_plist(app, privacy) if privacy.is_file() else None,
        profile=_read_profile(app, profile) if profile is not None else None,
    )


def _homes(folder: Path) -> list[Path]:
    """Where a bundle's Info.plist can be: a Mac app, an iPhone app or framework, a Mac framework."""
    versions: list[Path] = [place / "Resources" for place in sorted((folder / "Versions").glob("*"), reverse=True) if not place.is_symlink()]
    return [folder / "Contents", folder, folder / "Resources", *versions]


def _main_binary(folder: Path, info: Mapping[str, object] | None) -> Path | None:
    name: object = info.get("CFBundleExecutable") if info is not None else None
    wanted: str = name if isinstance(name, str) else folder.stem
    places: list[Path] = [folder / "Contents/MacOS" / wanted, folder / wanted, *sorted((folder / "Versions").glob(f"*/{wanted}"), reverse=True)]
    return next((file.resolve() for file in places if file.is_file() and _starts_like_macho(file)), None)


def _starts_like_macho(file: Path) -> bool:
    with file.open("rb") as stream:
        return is_macho(stream.read(8))


def _slices(app: Path, file: Path) -> tuple[Slice, ...]:
    try:
        return read_macho(file.read_bytes())
    except MachOError as error:
        raise BundleError(f"{_place(app, file)} is {error}") from error


def read_plist(app: Path, file: Path) -> Mapping[str, object]:
    """A property list, in XML or binary."""
    try:
        value: object = plistlib.loads(file.read_bytes())
    except (plistlib.InvalidFileException, ExpatError, ValueError, OSError, IndexError) as error:
        raise BundleError(f"{_place(app, file)} is not a property list: {error}") from error
    if not isinstance(value, dict):
        raise BundleError(f"{_place(app, file)} is not a dictionary")
    return value


def _read_profile(app: Path, file: Path) -> Profile:
    """The property list inside a signed profile. Its signature is not checked: that needs Apple's certificates."""
    match: re.Match[bytes] | None = PLIST_IN_CMS.search(file.read_bytes())
    try:
        value: object = plistlib.loads(match.group()) if match is not None else None
    except (plistlib.InvalidFileException, ExpatError, ValueError) as error:
        raise BundleError(f"{_place(app, file)} holds a broken property list: {error}") from error
    expires: object = value.get("ExpirationDate") if isinstance(value, dict) else None
    entitlements: object = value.get("Entitlements") if isinstance(value, dict) else None
    if not isinstance(value, dict) or not isinstance(expires, datetime) or not isinstance(entitlements, dict):
        raise BundleError(f"{_place(app, file)} is not a provisioning profile")
    return Profile(str(value.get("Name", "")), expires.replace(tzinfo=timezone.utc), entitlements)


def _place(app: Path, file: Path) -> str:
    home: Path = app.resolve()
    resolved: Path = file.resolve()
    return resolved.relative_to(home).as_posix() if resolved.is_relative_to(home) else file.name


def missing_libraries(item: Item, program: Item) -> list[str]:
    """Libraries that the item loads by a path inside the app, but that are not there. Weak ones may be missing.

    `program` is what runs: a watch app and an extension look in their own folders, not in those of the app around them.
    """
    if item.binary is None or program.binary is None:
        return []
    missing: list[str] = []
    for part in item.slices:
        paths: Sequence[str] = [*part.search_paths, *(path for slice_ in program.slices for path in slice_.search_paths)]
        for library in part.libraries:
            if library.weak or not library.path.startswith("@") or library.path in missing:
                continue
            if not _is_there(library.path, paths, loader=item.binary.parent, program=program.binary.parent):
                missing.append(library.path)
    return missing


def _is_there(path: str, search_paths: Sequence[str], loader: Path, program: Path) -> bool:
    if path.startswith("@rpath/"):
        name: str = path[len("@rpath/") :]
        # The Swift libraries are part of the system since iOS 12.2 and macOS 10.14.4.
        if name.startswith("libswift") and "/usr/lib/swift" in search_paths:
            return True
        return any(_is_there(f"{place.rstrip('/')}/{name}", (), loader, program) for place in search_paths if place.startswith("@"))
    known: dict[str, Path] = {"@executable_path": program, "@loader_path": loader}
    start, _, rest = path.partition("/")
    return start in known and (known[start] / rest).is_file()
