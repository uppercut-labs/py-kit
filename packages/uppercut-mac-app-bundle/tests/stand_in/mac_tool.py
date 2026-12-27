"""Stands in for the Mac tools the package starts. Called as `mac_tool.py <tool> <arguments>`.

It keeps the parts of their behaviour that the package relies on. codesign writes its signature into the item, refuses
an app whose inner code is not signed, and notices a file that changed after signing. ditto and hdiutil keep what they
were given, so that a test can look inside. notarytool answers with the fields of Apple's documentation. The texts of
codesign's and hdiutil's errors are the real ones as people quote them; the format of the signature is made up. That
codesign takes a bundle's own program for the bundle is in Apple's source (Security, DiskRep::bestGuess).

Switches are files in $STAND_IN. Every call goes to $STAND_IN/calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Final, NoReturn

STAND_IN: Final[Path] = Path(os.environ["STAND_IN"])
MARK: Final[bytes] = b"\n#stand-in-signature:"
MACHO: Final[tuple[bytes, ...]] = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def fail(message: str, status: int = 1) -> NoReturn:
    print(message, file=sys.stderr)
    sys.exit(status)


def value(arguments: list[str], option: str) -> str | None:
    return arguments[arguments.index(option) + 1] if option in arguments else None


def split(data: bytes) -> tuple[bytes, dict[str, object] | None]:
    """An item without its signature, and the signature. A signed item can hold other signed ones."""
    body, mark, text = data.rpartition(MARK)
    if mark and text.endswith(b"}"):
        found: dict[str, object] = json.loads(text)
        return body, found
    return data, None


def signature(path: Path) -> dict[str, object] | None:
    body, found = split(path.read_bytes())
    return found if found and found["digest"] == hashlib.sha256(body).hexdigest() else None


def sign_file(path: Path, details: dict[str, object]) -> None:
    body: bytes = split(path.read_bytes())[0]
    details = {**details, "digest": hashlib.sha256(body).hexdigest()}
    path.write_bytes(body + MARK + json.dumps(details).encode())


def inside(bundle: Path) -> Path:
    return bundle / "Contents" if (bundle / "Contents").is_dir() else bundle


def bundle_of(program: Path) -> Path | None:
    """The bundle that `program` is the own program of."""
    if program.parent.name == "MacOS" and (program.parent.parent / "Info.plist").is_file():
        app: Path = program.parent.parent.parent
        return app if main_program(app) == program.name else None
    return None


def seal(app: Path) -> dict[str, str]:
    contents: Path = inside(app)
    return {
        str(path.relative_to(contents)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(contents.rglob("*"))
        if path.is_file()
        and not path.is_symlink()
        and "_CodeSignature" not in path.parts
        and path != contents / "CodeResources"
    }


def unsigned_code(app: Path) -> Path | None:
    for path in sorted(inside(app).rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if (path.read_bytes()[:4] in MACHO or path.parent.name == "MacOS") and signature(path) is None:
            return path
    return None


def codesign(arguments: list[str]) -> None:
    path: Path = Path(arguments[-1])
    path = path if path.is_dir() else bundle_of(path) or path
    if path.is_dir() and not (inside(path) / "Info.plist").is_file():
        fail(f"{path}: bundle format unrecognized, invalid, or unsuitable")
    seal_file: Path = inside(path) / "_CodeSignature" / "CodeResources"
    if "--verify" in arguments:
        if not seal_file.exists():
            fail(f"{path}: code object is not signed at all")
        inner: Path | None = unsigned_code(path)
        if inner is not None:
            fail(f"{path}: code object is not signed at all\nIn subcomponent: {inner}")
        if json.loads(seal_file.read_text(encoding="utf-8"))["files"] != seal(path):
            fail(f"{path}: a sealed resource is missing or invalid")
        print(f"{path}: valid on disk\n{path}: satisfies its Designated Requirement", file=sys.stderr)
        return
    if "--display" in arguments:
        if path.is_dir():
            details: dict[str, object] | None = (
                json.loads(seal_file.read_text(encoding="utf-8")) if seal_file.exists() else None
            )
        else:
            details = signature(path)
        if details is None:
            fail(f"{path}: code object is not signed at all")
        ad_hoc: bool = details["identity"] == "-"
        flags: str = "0x2(adhoc)" if ad_hoc else "0x10000(runtime)" if details["runtime"] else "0x0(none)"
        lines: list[str] = [
            f"Executable={path}",
            f"CodeDirectory v=20500 size=750 flags={flags} hashes=13+7 location=embedded",
        ]
        if ad_hoc:
            lines += ["Signature=adhoc", "TeamIdentifier=not set"]
        else:
            lines += [f"Authority={details['identity']}", "Authority=Developer ID Certification Authority"]
            lines += ["Authority=Apple Root CA", "TeamIdentifier=TEAM"]
        print("\n".join(lines), file=sys.stderr)
        return
    if "--deep" in arguments:
        fail("stand-in codesign: the package must not sign with --deep")
    if (STAND_IN / "locked-keychain").exists():
        fail(f"{path}: errSecInternalComponent")
    signed: dict[str, object] = {
        "identity": value(arguments, "--sign"),
        "runtime": "runtime" in arguments,
        "entitlements": value(arguments, "--entitlements"),
        "identifier": value(arguments, "--identifier"),
    }
    if path.is_dir():
        main: Path = inside(path) / "MacOS" / main_program(path)
        sign_file(main, signed)
        inner = unsigned_code(path)
        if inner is not None:
            fail(f"{path}: code object is not signed at all\nIn subcomponent: {inner}")
        seal_file.parent.mkdir(exist_ok=True)
        seal_file.write_text(json.dumps({**signed, "files": seal(path)}), encoding="utf-8")
    else:
        sign_file(path, signed)


def main_program(app: Path) -> str:
    import plistlib

    return str(plistlib.loads((inside(app) / "Info.plist").read_bytes())["CFBundleExecutable"])


class UnflaggedName(zipfile.ZipInfo):
    """A name as the real ditto writes it: in UTF-8, without the flag that says so."""

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:
        return self.filename.encode("utf-8"), self.flag_bits & ~0x800


def ditto(arguments: list[str]) -> None:
    source, destination = Path(arguments[-2]), Path(arguments[-1])
    if arguments[0] != "-c":
        shutil.copytree(source, destination, symlinks=True)
        if (STAND_IN / "damaging-copy").exists():
            (destination / "Contents" / "Info.plist").write_bytes(b"damaged")
        return
    if arguments[:3] != ["-c", "-k", "--keepParent"]:
        fail(f"stand-in ditto: {arguments} is not covered")
    with zipfile.ZipFile(destination, "w") as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.writestr(UnflaggedName(str(Path(source.name) / path.relative_to(source))), path.read_bytes())


def hdiutil(arguments: list[str]) -> None:
    if "-quiet" in arguments:
        os.close(1)  # as the manual page says: only the exit status is left
        os.close(2)
    image: Path = Path(arguments[-1])
    if arguments[0] == "create":
        if image.suffix != ".dmg":
            image = image.with_name(f"{image.name}.dmg")
        busy: Path = STAND_IN / "busy"
        if busy.exists() and int(busy.read_text(encoding="utf-8")) > 0:
            busy.write_text(str(int(busy.read_text(encoding="utf-8")) - 1), encoding="utf-8")
            fail("hdiutil: create failed - Resource busy")
        if image.exists():
            fail("hdiutil: create failed - File exists")
        with tarfile.open(image, "w") as archive:
            archive.add(str(value(arguments, "-srcfolder")), arcname=str(value(arguments, "-volname")))
    elif arguments[0] != "verify" or not tarfile.is_tarfile(image):
        fail("hdiutil: verify failed - corrupt image")


def xcrun(arguments: list[str]) -> None:
    if arguments[:2] == ["notarytool", "submit"]:
        status: str = (
            (STAND_IN / "notary").read_text(encoding="utf-8") if (STAND_IN / "notary").exists() else "Accepted"
        )
        identifier: str = "2efe2717-52ef-43a5-96dc-0797e4ca1041"
        print(json.dumps({"id": identifier, "status": status, "message": "Processing complete"}))
    elif arguments[:2] == ["notarytool", "log"]:
        issue: dict[str, str] = {"message": "The signature of the binary is invalid.", "severity": "error"}
        print(json.dumps({"jobId": arguments[2], "status": "Invalid", "issues": [issue]}))
    elif arguments[:2] == ["stapler", "staple"]:
        path: Path = Path(arguments[2])
        if path.is_dir():
            (path / "Contents" / "CodeResources").write_text("ticket", encoding="utf-8")
        else:
            with path.open("ab") as file:
                file.write(b"ticket")
    elif arguments[:2] != ["stapler", "validate"]:
        fail(f"stand-in xcrun: {arguments} is not covered")


def sips(arguments: list[str]) -> None:
    from PIL import Image

    pixels: int = int(str(value(arguments, "-z")))
    source: str = arguments[arguments.index("-z") + 3]
    with Image.open(source) as image:
        image.resize((pixels, pixels)).save(str(value(arguments, "--out")), format="PNG")


def iconutil(arguments: list[str]) -> None:
    """Like the real one: the two smallest sizes as ARGB (here without their pixels), the others as PNG."""
    from PIL import Image

    folder: Path = Path(arguments[-1])
    if arguments[:3] != ["--convert", "icns", "--output"] or folder.suffix != ".iconset":
        fail(f"stand-in iconutil: {arguments} is not covered")
    kinds: dict[str, str] = {
        "16x16": "ic04", "16x16@2x": "ic11", "32x32": "ic05", "32x32@2x": "ic12", "128x128": "ic07",
        "128x128@2x": "ic13", "256x256": "ic08", "256x256@2x": "ic14", "512x512": "ic09", "512x512@2x": "ic10",
    }  # fmt: skip
    body: bytes = b""
    for name, kind in kinds.items():
        file: Path = folder / f"icon_{name}.png"
        points, _, scale = name.partition("@")
        with Image.open(file) as image:
            if image.width != int(points.split("x")[0]) * (2 if scale else 1):
                fail(f"{file}: error: wrong size\n{folder}:error: Failed to generate ICNS.")
        data: bytes = b"ARGB" if kind in ("ic04", "ic05") else file.read_bytes()
        body += kind.encode() + (len(data) + 8).to_bytes(4, "big") + data
    Path(arguments[3]).write_bytes(b"icns" + (len(body) + 8).to_bytes(4, "big") + body)


def xattr(arguments: list[str]) -> None:
    if arguments[0] != "-cr" or not Path(arguments[1]).is_dir():
        fail(f"stand-in xattr: {arguments} is not covered")
    for path in Path(arguments[1]).rglob("*"):
        if not path.is_symlink() and not path.stat().st_mode & 0o200:
            fail(f"xattr: [Errno 13] Permission denied: '{path}'")


tool: str = sys.argv[1]
given: list[str] = sys.argv[2:]
with (STAND_IN / "calls").open("a") as calls:
    calls.write(json.dumps([tool, *given]) + "\n")
{
    "codesign": codesign,
    "ditto": ditto,
    "hdiutil": hdiutil,
    "xcrun": xcrun,
    "sips": sips,
    "iconutil": iconutil,
    "xattr": xattr,
}[tool](given)
