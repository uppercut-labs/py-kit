"""Put an app together from built files, and sign it from the inside out."""

from __future__ import annotations

import plistlib
import shutil
import tempfile
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from dataclasses import replace as with_changes
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

from .checks import app_info, check_app, inner_links
from .errors import BundleError
from .icns import make_icon
from .info import PlistValue, info_plist
from .libraries import BundledLibrary, bundle_libraries
from .macho import MachO, Version, read_macho, version_text
from .tools import AD_HOC, clear_attributes, make_writable, sign, verify_signature

_ICON: Final[str] = "AppIcon"
_NESTED_BUNDLES: Final[frozenset[str]] = frozenset({".app", ".appex", ".framework", ".xpc", ".bundle", ".plugin"})
_CODE_FOLDERS: Final[tuple[str, ...]] = ("MacOS", "Helpers")


@dataclass(frozen=True)
class AppSpec:
    """What goes into the app. Mappings are from a path inside the app to the file or folder to copy."""

    name: str
    identifier: str
    version: str
    executables: Mapping[str, Path]
    """By name in Contents/MacOS. The first one is the program that Finder starts. It may be a script."""
    build: str | None = None
    minimum_macos: str | None = None
    """Read from the programs when it is not given. Lower than what they need is an error."""
    icon: Path | None = None
    resources: Mapping[str, Path] = field(default_factory=dict)
    """By path in Contents/Resources."""
    info: Mapping[str, PlistValue] = field(default_factory=dict)
    copy_libraries: bool = False
    library_folders: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Signing:
    """How to sign. The default is an ad-hoc signature, which runs on this Mac without an Apple account."""

    identity: str = AD_HOC
    entitlements: Path | None = None
    """For the app itself. Programs beside it get none."""
    hardened: bool = False
    """The hardened runtime, which notarizing needs. A Developer ID signature always has it."""


_AD_HOC_SIGNING: Final[Signing] = Signing()


@dataclass(frozen=True)
class BuiltApp:
    path: Path
    version: str
    minimum_macos: str
    architectures: tuple[str, ...]
    libraries: tuple[BundledLibrary, ...]
    signed_with: str | None


def build_app(spec: AppSpec, folder: Path, signing: Signing | None = _AD_HOC_SIGNING) -> BuiltApp:
    """Build `<name>.app` in `folder`. `signing=None` leaves it unsigned, and is the only way to build off a Mac.

    It is put together, signed and checked beside its final place, so a build that fails leaves the last app alone.
    An app that is there is replaced only when it has the same bundle ID.
    """
    if not spec.executables:
        raise BundleError("an app needs a program")
    # codesign seals "é" as one character and then looks for "e" with an accent, unless the name has that form already.
    decomposed: dict[str, Path] = {unicodedata.normalize("NFD", name): path for name, path in spec.executables.items()}
    spec = with_changes(spec, executables=decomposed)
    folder.mkdir(parents=True, exist_ok=True)
    target: Path = folder / f"{spec.name}.app"
    assert_same_app(target, spec.identifier)
    with tempfile.TemporaryDirectory(prefix=".mac-app-bundle-", dir=folder) as work:
        app: Path = Path(work) / target.name
        libraries: tuple[BundledLibrary, ...] = _assemble(spec, app)
        problems: tuple[str, ...] = check_app(app)
        if problems:
            raise BundleError("the app is not right: " + "; ".join(problems))
        if signing is not None:
            sign_app(app, signing)
        replace(app, target)
    info: Mapping[str, object] = app_info(target)
    main: Path = target / "Contents" / "MacOS" / next(iter(spec.executables))
    macho: MachO | None = next(
        (found for found in (read_macho(path) for path in (main, *sorted(main.parent.iterdir()))) if found), None
    )
    return BuiltApp(
        target,
        str(info["CFBundleShortVersionString"]),
        str(info["LSMinimumSystemVersion"]),
        macho.architectures if macho else (),
        libraries,
        signing.identity if signing else None,
    )


def sign_app(app: Path, signing: Signing) -> None:
    """Sign every item in the app before the item that holds or uses it, then the app, and verify the result."""
    info: Mapping[str, object] = app_info(app)
    identifier: str = str(info["CFBundleIdentifier"])
    hardened: bool = signing.hardened or signing.identity != AD_HOC
    make_writable(app)
    clear_attributes(app)
    for item in signing_order(app):
        macho: MachO | None = read_macho(item) if item.is_file() else None
        program: bool = macho is not None and macho.kind == "executable"
        sign(
            item,
            signing.identity,
            hardened=hardened and (program or item.is_dir()),
            identifier=f"{identifier}.{item.name}" if program else None,
        )
    sign(app, signing.identity, hardened=hardened, entitlements=signing.entitlements)
    verify_signature(app)


def signing_order(app: Path) -> tuple[Path, ...]:
    """What has to be signed before the app itself, in order.

    A bundle's own program is signed with the bundle, and is not in the list: codesign takes the path of such a program
    for the whole bundle, and would seal it before the rest of its code is signed. A bundle among the resources that
    holds no code, as Swift packages make them, is not in the list either: it counts as files of the app, and codesign
    refuses one without an Info.plist.
    """
    contents: Path = app / "Contents"
    main: Path = contents / "MacOS" / str(app_info(app)["CFBundleExecutable"])
    files: list[Path] = []
    folders: list[Path] = []
    for path in sorted(contents.rglob("*")):
        if path.is_symlink() or path == main:
            continue
        in_code_folder: bool = path.parent.name in _CODE_FOLDERS and path.parent.parent.name == "Contents"
        if path.is_dir():
            if path.suffix in _NESTED_BUNDLES:
                folders.append(path)
        elif in_code_folder or read_macho(path) is not None:
            files.append(path)
    bundles: list[Path] = [
        folder
        for folder in folders
        # Also the resources of an app or framework inside this one.
        if "Resources" not in folder.relative_to(contents).parts or any(folder in file.parents for file in files)
    ]
    owners: dict[Path, Path] = {}
    for bundle in bundles:
        program: Path = _program_of(bundle)
        owners.update({file: bundle for file in files if file.resolve() == program})
    code: list[Path] = sorted([*bundles, *(file for file in files if file not in owners)])
    needs: dict[Path, list[Path]] = {}
    for path in code:
        inside: list[Path] = [other for other in code if path in other.parents]
        programs: list[Path] = [file for file, bundle in owners.items() if bundle == path] or [path]
        linked: list[Path] = [owners.get(file, file) for item in programs for file in inner_links(app, item)]
        needs[path] = inside + [other for other in linked if other in code]
    ordered: list[Path] = []
    seen: set[Path] = set()

    def visit(path: Path) -> None:
        if path in seen:  # also ends a circle of libraries that link each other
            return
        seen.add(path)
        for needed in needs[path]:
            visit(needed)
        ordered.append(path)

    for path in code:
        visit(path)
    return tuple(ordered)


def _program_of(bundle: Path) -> Path:
    """The program or library that a bundle inside the app is there for, with every link followed."""
    for place, programs in (("Contents", "Contents/MacOS"), ("Resources", "."), (".", ".")):
        try:
            with (bundle / place / "Info.plist").open("rb") as file:
                info: object = plistlib.load(file)
        except (OSError, plistlib.InvalidFileException, ExpatError, ValueError):
            continue
        if isinstance(info, dict) and info.get("CFBundleExecutable"):
            return (bundle / programs / str(info["CFBundleExecutable"])).resolve()
    return (bundle / bundle.stem).resolve()


def assert_same_app(target: Path, identifier: str) -> None:
    """Refuse to replace anything at `target` that is not an earlier build of the same app."""
    if not target.exists() and not target.is_symlink():
        return
    try:
        found: object = app_info(target).get("CFBundleIdentifier")
    except BundleError as error:
        raise BundleError(f"{target} is there and is not an app. It was left alone") from error
    if found != identifier:
        raise BundleError(f"{target} is {found}, not {identifier}. It was left alone")


def replace(app: Path, target: Path) -> None:
    """Move `app` to `target` on the same disk. The app that was there goes only once the new one is in place."""
    if not target.exists():
        app.rename(target)
        return
    old: Path = Path(tempfile.mkdtemp(prefix=".mac-app-bundle-old-", dir=target.parent))
    try:
        target.rename(old / target.name)
        try:
            app.rename(target)
        except OSError:
            (old / target.name).rename(target)
            raise
    finally:
        if target.exists():  # when the old app could not go back, it is still in there
            shutil.rmtree(old, ignore_errors=True)


def _assemble(spec: AppSpec, app: Path) -> tuple[BundledLibrary, ...]:
    contents: Path = app / "Contents"
    programs: Path = contents / "MacOS"
    resources: Path = contents / "Resources"
    programs.mkdir(parents=True)
    resources.mkdir()
    copies: list[tuple[Path, Path]] = []
    for name, source in spec.executables.items():
        if not source.is_file():
            raise BundleError(f"there is no program {source}")
        copy: Path = _inside(programs, name)
        shutil.copyfile(source, copy)
        copy.chmod(0o755)
        copies.append((source.resolve(), copy))
    for name, source in spec.resources.items():
        _copy(source, _inside(resources, name))
    if spec.icon is not None:
        if not spec.icon.is_file():
            raise BundleError(f"there is no icon {spec.icon}")
        make_icon(spec.icon, resources / f"{_ICON}.icns")
    libraries: tuple[BundledLibrary, ...] = ()
    if spec.copy_libraries:
        libraries = bundle_libraries(copies, contents / "Frameworks", spec.library_folders)
    info: dict[str, PlistValue] = info_plist(
        name=spec.name,
        identifier=spec.identifier,
        version=spec.version,
        build=spec.build,
        executable=next(iter(spec.executables)),
        minimum_macos=spec.minimum_macos or _needed_macos(contents),
        icon=_ICON if spec.icon else None,
        extra=spec.info,
    )
    with (contents / "Info.plist").open("wb") as file:
        plistlib.dump(info, file)
    return libraries


def _needed_macos(contents: Path) -> str:
    needed: list[Version] = []
    for path in contents.rglob("*"):
        macho: MachO | None = read_macho(path) if path.is_file() and not path.is_symlink() else None
        if macho is not None and macho.minimum_macos is not None:
            needed.append(macho.minimum_macos)
    if not needed:
        raise BundleError("no file in the app says which macOS it needs, so say it")
    return version_text(max(needed))


def _inside(folder: Path, name: str) -> Path:
    path: Path = folder / name
    if not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise BundleError(f"{name!r} is not a path inside the app")
    if path.exists():
        raise BundleError(f"two files are to be {name} in the app")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _copy(source: Path, destination: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True)
    elif source.is_file():
        shutil.copy2(source, destination)
    else:
        raise BundleError(f"there is no {source}")
