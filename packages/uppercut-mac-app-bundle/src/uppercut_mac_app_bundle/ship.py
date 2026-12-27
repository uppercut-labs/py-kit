"""Install an app, pack it for download, and have Apple notarize it."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unicodedata
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .bundle import assert_same_app, replace
from .checks import app_info
from .errors import BundleError
from .macho import MachO, read_macho
from .tools import (
    AD_HOC,
    copy_tree,
    create_disk_image,
    describe_signature,
    notary_log,
    sign,
    staple,
    submit_to_notary,
    verify_signature,
    zip_app,
)

_APPLICATIONS: Final[Path] = Path("/Applications")


@dataclass(frozen=True)
class Package:
    """A file to download. Its checksum is also beside it, as `<file>.sha256`."""

    path: Path
    sha256: str


def install_app(app: Path, folder: Path = _APPLICATIONS) -> Path:
    """Copy the app into `folder` and verify the copy before it takes the place of an earlier build."""
    identifier: str = str(app_info(app)["CFBundleIdentifier"])
    target: Path = folder / app.name
    if app.resolve() == target.resolve():
        raise BundleError(f"{app} is installed there already")
    assert_same_app(target, identifier)
    with tempfile.TemporaryDirectory(prefix=".mac-app-bundle-", dir=folder) as work:
        copy: Path = Path(work) / app.name
        copy_tree(app, copy)
        verify_signature(copy)
        replace(copy, target)
    return target


def pack_zip(app: Path, folder: Path, name: str = "") -> Package:
    """Zip the app the way Finder does, which keeps links and signatures."""
    archive: Path = _free(folder, name or f"{default_name(app)}.zip")
    zip_app(app, archive)
    program: str = f"{app.name}/Contents/MacOS/{app_info(app)['CFBundleExecutable']}"
    with zipfile.ZipFile(archive) as packed:
        is_whole: bool = packed.testzip() is None and _composed(program) in map(_name_in_zip, packed.infolist())
    if not is_whole:
        archive.unlink()
        raise BundleError(f"{archive} did not hold the app, so it was removed")
    return _with_checksum(archive)


def pack_disk_image(
    app: Path, folder: Path, name: str = "", extra: Mapping[str, Path] = {}, identity: str = AD_HOC
) -> Package:
    """A disk image with the app, a link to Applications and the `extra` files, such as a licence."""
    if name and not name.endswith(".dmg"):
        raise BundleError(f"a disk image needs a name that ends in .dmg, not {name}")  # hdiutil adds it by itself
    image: Path = _free(folder, name or f"{default_name(app)}.dmg")
    with tempfile.TemporaryDirectory(prefix="mac-app-bundle-") as work:
        stage: Path = Path(work) / "image"
        stage.mkdir()
        copy_tree(app, stage / app.name)
        (stage / "Applications").symlink_to(_APPLICATIONS)
        for shown, source in extra.items():
            if "/" in shown or (stage / shown).exists() or not source.is_file():
                raise BundleError(f"{source} cannot go into the disk image as {shown}")
            shutil.copy2(source, stage / shown)
        info: Mapping[str, object] = app_info(app)
        create_disk_image(stage, f"{app.stem} {info['CFBundleShortVersionString']}", image)
    if identity != AD_HOC:
        sign(image, identity)
    return _with_checksum(image)


def notarize(path: Path, profile: str) -> str:
    """Have Apple check an app or disk image, attach the ticket, and return the submission's ID.

    `profile` is a name in your keychain, stored once with `xcrun notarytool store-credentials`. A zip cannot carry a
    ticket: notarize the app, then zip it.
    """
    if path.suffix not in (".app", ".dmg"):
        raise BundleError(f"{path} is neither an app nor a disk image. For a zip, notarize the app and zip it again")
    signature: str = describe_signature(path)
    if "Authority=Developer ID Application" not in signature:
        raise BundleError(f"{path} is not signed with a Developer ID, which notarizing needs")
    if path.suffix == ".app":
        with tempfile.TemporaryDirectory(prefix="mac-app-bundle-") as work:
            archive: Path = Path(work) / f"{path.stem}.zip"
            zip_app(path, archive)
            answer: str = submit_to_notary(archive, profile)
    else:
        answer = submit_to_notary(path, profile)
    result: Mapping[str, object] = _json_object(answer)
    submission: str = str(result.get("id", ""))
    if result.get("status") != "Accepted":
        why: str = notary_log(submission, profile) if submission else answer
        raise BundleError(f"Apple answered {result.get('status', 'without a status')} for {path}: {why.strip()}")
    staple(path)
    if path.suffix == ".dmg" and _checksum_file(path).exists():
        _with_checksum(path)  # the ticket changed the file
    return submission


def default_name(app: Path) -> str:
    """`Name-1.2.0-macos-arm64`, from the app itself."""
    info: Mapping[str, object] = app_info(app)
    architectures: tuple[str, ...] = ()
    for path in sorted((app / "Contents" / "MacOS").iterdir()):
        macho: MachO | None = read_macho(path) if path.is_file() else None
        if macho is not None:
            architectures = macho.architectures
            break
    kind: str = "universal" if len(architectures) > 1 else "".join(architectures) or "any"
    return f"{app.stem.replace(' ', '-')}-{info['CFBundleShortVersionString']}-macos-{kind}"


def _name_in_zip(entry: zipfile.ZipInfo) -> str:
    """ditto writes names in UTF-8 without the flag that says so, and Python then reads them in the code page of DOS."""
    says_utf8: bool = bool(entry.flag_bits & 0x800)
    return _composed(entry.filename if says_utf8 else entry.filename.encode("cp437").decode("utf-8", "replace"))


def _composed(name: str) -> str:
    """One form for a name whose accents may be characters of their own."""
    return unicodedata.normalize("NFC", name)


def _free(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path: Path = folder / name
    if path.exists():
        raise BundleError(f"{path} is there already. A file that may have been published is not replaced")
    return path


def _checksum_file(path: Path) -> Path:
    return path.with_name(f"{path.name}.sha256")


def _with_checksum(path: Path) -> Package:
    digest: str = hashlib.sha256(path.read_bytes()).hexdigest()
    _checksum_file(path).write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return Package(path, digest)


def _json_object(text: str) -> Mapping[str, object]:
    start: int = text.find("{")
    try:
        value: object = json.loads(text[start:]) if start >= 0 else None
    except json.JSONDecodeError as error:
        raise BundleError(f"notarytool did not answer in JSON: {text.strip()}") from error
    if not isinstance(value, dict):
        raise BundleError(f"notarytool did not answer in JSON: {text.strip()}")
    return value
