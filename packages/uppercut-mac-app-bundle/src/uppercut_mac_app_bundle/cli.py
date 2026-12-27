"""The mac-app-bundle command."""

from __future__ import annotations

import argparse
import json
import plistlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

from .bundle import AppSpec, BuiltApp, Signing, build_app
from .checks import check_app
from .errors import BundleError
from .info import PlistValue
from .ship import Package, install_app, notarize, pack_disk_image, pack_zip
from .tools import AD_HOC, verify_signature

_WRONG: Final[int] = 1


def main(arguments: Sequence[str] | None = None) -> int:
    options: argparse.Namespace = _parser().parse_args(arguments)
    try:
        return _run(options)
    except (BundleError, OSError) as error:
        print(f"mac-app-bundle: {error}", file=sys.stderr)
        return _WRONG


def _run(options: argparse.Namespace) -> int:
    if options.action == "build":
        _print_built(_build(options), options.json)
    elif options.action == "check":
        problems: tuple[str, ...] = check_app(options.app, options.arch, options.forbid)
        for problem in problems:
            print(f"mac-app-bundle: {problem}", file=sys.stderr)
        if problems:
            return _WRONG
        if not options.no_signature:
            verify_signature(options.app)
        print(f"{options.app}: nothing wrong")
    elif options.action == "install":
        print(install_app(options.app, options.to))
    elif options.action == "zip":
        _print_package(pack_zip(options.app, options.out, options.name))
    elif options.action == "dmg":
        extra: dict[str, Path] = _named_paths(options.add)
        _print_package(pack_disk_image(options.app, options.out, options.name, extra, options.identity))
    else:
        print(f"accepted by Apple, submission {notarize(options.path, options.profile)}")
    return 0


def _build(options: argparse.Namespace) -> BuiltApp:
    extra: dict[str, PlistValue] = {}
    if options.info_file is not None:
        extra.update(_read_plist(options.info_file))
    for item in options.info:
        key, separator, value = item.partition("=")
        if not separator or not key:
            raise BundleError(f"--info needs KEY=value, not {item!r}")
        extra[key] = _plist_value(value)
    spec: AppSpec = AppSpec(
        name=options.name,
        identifier=options.id,
        version=options.version,
        executables=_named_paths(options.binary),
        build=options.build_number,
        minimum_macos=options.min_macos,
        icon=options.icon,
        resources=_named_paths(options.resource),
        info=extra,
        copy_libraries=options.libraries,
        library_folders=tuple(options.library_folder),
    )
    signing: Signing = Signing(options.identity, options.entitlements, options.hardened)
    return build_app(spec, options.out, None if options.no_sign else signing)


def _named_paths(items: Sequence[str]) -> dict[str, Path]:
    """`file` keeps its own name. `file=name` gives it another one."""
    named: dict[str, Path] = {}
    for item in items:
        path, separator, name = item.partition("=")
        name = name if separator else Path(path).name
        if name in named:
            raise BundleError(f"two files are to be called {name}")
        named[name] = Path(path)
    return named


def _plist_value(text: str) -> PlistValue:
    if text in ("true", "false"):
        return text == "true"
    return int(text) if text.isascii() and text.isdigit() else text


def _read_plist(path: Path) -> dict[str, PlistValue]:
    try:
        with path.open("rb") as file:
            value: object = plistlib.load(file)
    except (plistlib.InvalidFileException, ExpatError, ValueError) as error:
        raise BundleError(f"{path} is not a property list") from error
    if not isinstance(value, dict):
        raise BundleError(f"{path} holds no keys")
    return value


def _print_built(built: BuiltApp, as_json: bool) -> None:
    if as_json:
        record: dict[str, object] = {
            "app": str(built.path),
            "version": built.version,
            "minimumMacos": built.minimum_macos,
            "architectures": built.architectures,
            "signedWith": built.signed_with,
            "libraries": [{"name": item.name, "source": str(item.source)} for item in built.libraries],
        }
        print(json.dumps(record, indent=2))
        return
    for item in built.libraries:
        print(f"copied {item.name} from {item.source}", file=sys.stderr)
    print(built.path)


def _print_package(package: Package) -> None:
    print(package.path)
    print(f"sha256 {package.sha256}", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(prog="mac-app-bundle", description=__doc__)
    actions: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(
        dest="action", required=True, metavar="action"
    )

    build: argparse.ArgumentParser = actions.add_parser("build", help="put an app together and sign it")
    build.add_argument("--name", required=True, help="the app's name, without .app")
    build.add_argument("--id", required=True, help="the bundle ID, such as com.example.app")
    build.add_argument("--version", required=True, help="such as 1.2.0")
    build.add_argument(
        "--binary", required=True, action="append", metavar="FILE[=NAME]",
        help="a built program. The first one is what Finder starts",
    )  # fmt: skip
    build.add_argument("--out", required=True, type=Path, help="the folder for the app")
    build.add_argument("--build-number", help="default: the version")
    build.add_argument("--min-macos", help="default: what the programs and libraries need")
    build.add_argument("--icon", type=Path, help="an .icns file, or a square PNG of at least 1024 pixels")
    build.add_argument("--resource", action="append", default=[], metavar="PATH[=NAME]", help="for Contents/Resources")
    build.add_argument("--info", action="append", default=[], metavar="KEY=VALUE", help="another key for Info.plist")
    build.add_argument("--info-file", type=Path, help="a property list with more keys for Info.plist")
    build.add_argument("--libraries", action="store_true", help="copy the libraries that are not part of macOS")
    build.add_argument("--library-folder", action="append", default=[], type=Path, help="search here too")
    build.add_argument("--identity", default=AD_HOC, help="the signing identity (default: ad hoc)")
    build.add_argument("--entitlements", type=Path, help="for the app itself")
    build.add_argument("--hardened", action="store_true", help="the hardened runtime, also with an ad-hoc signature")
    build.add_argument("--no-sign", action="store_true", help="leave it unsigned")
    build.add_argument("--json", action="store_true", help="print what was built as JSON")

    check: argparse.ArgumentParser = actions.add_parser("check", help="say what would stop an app on another Mac")
    check.add_argument("app", type=Path)
    check.add_argument("--arch", action="append", default=[], help="every program and library must have it")
    check.add_argument("--forbid", action="append", default=[], metavar="TEXT", help="no file may hold this text")
    check.add_argument("--no-signature", action="store_true", help="do not verify the signature")

    install: argparse.ArgumentParser = actions.add_parser("install", help="put an app into Applications")
    install.add_argument("app", type=Path)
    install.add_argument("--to", type=Path, default=Path("/Applications"))

    for action, text in (("zip", "pack an app as a zip"), ("dmg", "pack an app as a disk image")):
        pack: argparse.ArgumentParser = actions.add_parser(action, help=text)
        pack.add_argument("app", type=Path)
        pack.add_argument("--out", required=True, type=Path, help="the folder for the file")
        pack.add_argument("--name", default="", help="default: <app>-<version>-macos-<architecture>")
        if action == "dmg":
            pack.add_argument(
                "--add", action="append", default=[], metavar="FILE[=NAME]", help="put this beside the app"
            )
            pack.add_argument("--identity", default=AD_HOC, help="sign the disk image too")

    notary: argparse.ArgumentParser = actions.add_parser("notarize", help="have Apple check an app or disk image")
    notary.add_argument("path", type=Path)
    notary.add_argument("--profile", required=True, help="the name of the credentials in your keychain")
    return parser
