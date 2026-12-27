"""The `apk-release-check` command."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, TypeAlias

from uppercut_apk_release_check.archive import ApkUnreadable
from uppercut_apk_release_check.check import (
    LARGE_PAGE,
    ApkFacts,
    Expected,
    Finding,
    check_apk,
    read_apk,
)
from uppercut_apk_release_check.native import SMALL_PAGE

PASSED: Final[int] = 0
FAILED: Final[int] = 1
NOT_CHECKED: Final[int] = 2

JsonObject: TypeAlias = dict[str, object]

CERTIFICATE: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")
# What the file given to --expect may hold. An option of the same name on the command line wins.
KEYS: Final[tuple[str, ...]] = (
    "package",
    "certificates",
    "min_sdk",
    "target_sdk",
    "permissions",
    "features",
    "abis",
    "max_bytes",
    "page_size",
    "allow_debuggable",
)


class WrongUse(Exception):
    """The command or its file of expectations does not say what to check."""


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    options: argparse.Namespace = _parser().parse_args(arguments)
    apk: Path = options.apk
    show_any_name()
    try:
        if options.command == "show":
            print(json.dumps(record(read_apk(apk)), indent=2))
            return PASSED
        return _check(apk, options)
    except ApkUnreadable as error:
        print(f"apk-release-check: {apk} was not checked: {error}", file=sys.stderr)
    except WrongUse as error:
        print(f"apk-release-check: {error}", file=sys.stderr)
    return NOT_CHECKED


def record(facts: ApkFacts) -> JsonObject:
    """The facts as a release record or an update feed needs them."""
    return {
        "file": facts.file_name,
        "bytes": facts.size,
        "sha256": facts.sha256,
        "package": facts.manifest.package,
        "version_code": facts.manifest.version_code,
        "version_name": facts.manifest.version_name,
        "certificates": list(facts.certificates),
        "signature_schemes": sorted({signer.scheme for signer in facts.signatures.signers}),
        "signature_problems": list(facts.signatures.problems),
        "min_sdk": facts.manifest.min_sdk,
        "target_sdk": facts.manifest.target_sdk,
        "debuggable": facts.manifest.is_debuggable,
        "permissions": list(facts.manifest.permissions),
        "features": list(facts.manifest.features),
        "abis": list(facts.abis),
    }


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="apk-release-check",
        description="Checks that an APK is the one you meant to ship, from the file alone.",
        epilog="Exit status: 0 every check passed, 1 one failed, 2 nothing was checked.",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(
        dest="command", required=True
    )
    show: argparse.ArgumentParser = commands.add_parser(
        "show", help="print what the APK is, as JSON"
    )
    show.add_argument("apk", type=Path)
    check: argparse.ArgumentParser = commands.add_parser(
        "check", help="hold it against what you expect"
    )
    check.add_argument("apk", type=Path)
    check.add_argument(
        "--expect",
        type=Path,
        metavar="FILE",
        help="a JSON file with the options below that stay the same",
    )
    version: argparse._MutuallyExclusiveGroup = check.add_mutually_exclusive_group(required=True)
    version.add_argument(
        "--newer-than",
        metavar="CODE",
        help="version code of the release before this one",
    )
    version.add_argument(
        "--first-release", action="store_true", help="there is no release before this one"
    )
    check.add_argument("--package")
    check.add_argument(
        "--certificate",
        action="append",
        dest="certificates",
        metavar="SHA256",
        help="SHA-256 of the release certificate, with or without colons",
    )
    check.add_argument("--min-sdk", type=_natural)
    check.add_argument("--target-sdk", type=_natural)
    check.add_argument(
        "--permission",
        action="append",
        dest="permissions",
        metavar="NAME",
        help="one allowed permission; name all of them",
    )
    check.add_argument(
        "--feature",
        action="append",
        dest="features",
        metavar="NAME",
        help="a uses-feature that must be there",
    )
    check.add_argument(
        "--abi",
        action="append",
        dest="abis",
        metavar="ABI",
        help="one processor type; name all of them",
    )
    check.add_argument("--max-bytes", type=_natural)
    check.add_argument(
        "--page-size",
        type=_natural,
        help=f"memory page size its 64-bit libraries must load with (default {LARGE_PAGE})",
    )
    check.add_argument("--allow-debuggable", action="store_true", default=None)
    check.add_argument(
        "--record",
        type=Path,
        metavar="FILE",
        help="write the facts here as JSON, only when every check passed",
    )
    return parser


def _natural(text: str) -> int:
    if not text.isascii() or not text.isdigit():
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number")
    try:
        return int(text)
    except ValueError as error:  # Python refuses thousands of digits
        raise argparse.ArgumentTypeError(f"a number of {len(text)} digits is too long") from error


def _check(apk: Path, options: argparse.Namespace) -> int:
    record_path: Path | None = options.record
    if record_path is not None:
        _remove_old_record(record_path, apk, options.expect)
    expected: Expected = _expected(options)
    facts: ApkFacts = read_apk(apk)
    findings: tuple[Finding, ...] = check_apk(facts, expected)
    for finding in findings:
        print(f"{finding.verdict:<4}  {finding.subject:<11}  {finding.detail}")
    failed: int = sum(finding.verdict == "FAIL" for finding in findings)
    if failed:
        print(
            f"apk-release-check: do not ship {apk.name}: {failed} of {len(findings)} checks failed",
            file=sys.stderr,
        )
        return FAILED
    print(f"sha256 {facts.sha256}")
    if record_path is not None:
        _write_record(record_path, json.dumps(record(facts), indent=2) + "\n")
    return PASSED


def _remove_old_record(path: Path, apk: Path, expect: Path | None) -> None:
    """An older record must not stand beside an APK that fails, or that was never checked."""
    try:
        for name, other in (("the APK", apk), ("the --expect file", expect)):
            if other is not None and path.exists() and other.exists() and path.samefile(other):
                raise WrongUse(f"--record names {name} itself, {path}")
        path.unlink(missing_ok=True)
    except OSError as error:
        raise WrongUse(f"the old record {path} could not be removed: {error.strerror}") from error


def _write_record(path: Path, text: str) -> None:
    """Gives the record its name only when it is whole, so a full disk never leaves half of one."""
    partial: Path = path.with_name(f"{path.name}.partial")
    try:
        partial.write_text(text, encoding="utf-8", newline="\n")
        partial.replace(path)
    except OSError as error:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise WrongUse(f"the record {path} could not be written: {error.strerror}") from error


def _expected(options: argparse.Namespace) -> Expected:
    pins: JsonObject = _read_pins(options.expect)
    given: JsonObject = vars(options)
    pins.update({key: given[key] for key in KEYS if given[key] is not None})
    package: object = pins.get("package")
    if not isinstance(package, str) or not package:
        raise WrongUse("say which package it must be, with --package or in the --expect file")
    certificates: tuple[str, ...] = tuple(
        _certificate(text) for text in _names(pins, "certificates") or ()
    )
    if not certificates:
        raise WrongUse("say who must have signed it, with --certificate or in the --expect file")
    allow_debuggable: object = pins.get("allow_debuggable", False)
    if not isinstance(allow_debuggable, bool):
        raise WrongUse("allow_debuggable is not true or false")
    newer_than: int | None = _last_version(options.newer_than)
    page_size: int | None = _number(pins, "page_size")
    if page_size is not None and (page_size == 0 or page_size % SMALL_PAGE != 0):
        raise WrongUse(f"page_size is not a multiple of {SMALL_PAGE}")
    return Expected(
        package=package,
        certificates=certificates,
        newer_than=newer_than,
        min_sdk=_number(pins, "min_sdk"),
        target_sdk=_number(pins, "target_sdk"),
        permissions=_names(pins, "permissions"),
        features=_names(pins, "features") or (),
        abis=_names(pins, "abis"),
        max_bytes=_number(pins, "max_bytes"),
        page_size=page_size or LARGE_PAGE,
        allow_debuggable=allow_debuggable,
    )


def _last_version(text: str | None) -> int | None:
    # Read here and not by argparse, which would end the program before the old record is removed.
    if text is None:
        return None
    try:
        return _natural(text)
    except argparse.ArgumentTypeError as error:
        raise WrongUse(f"--newer-than: {error}") from error


def _read_pins(path: Path | None) -> JsonObject:
    if path is None:
        return {}
    try:
        content: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise WrongUse(f"{path} could not be read: {error}") from error
    if not isinstance(content, dict):
        raise WrongUse(f"{path} is not a JSON object")
    unknown: list[str] = sorted(str(key) for key in content if key not in KEYS)
    if unknown:
        raise WrongUse(f"{path} has a key this check does not know: {', '.join(unknown)}")
    return {str(key): value for key, value in content.items()}


def _number(pins: JsonObject, key: str) -> int | None:
    value: object = pins.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise WrongUse(f"{key} is not a whole number")
    return value


def _names(pins: JsonObject, key: str) -> tuple[str, ...] | None:
    value: object = pins.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise WrongUse(f"{key} is not a list of names")
    return tuple(str(name) for name in value)


def _certificate(text: str) -> str:
    """The digest as this package writes it, from any of the forms the Android tools print."""
    digest: str = text.replace(":", "").strip().lower()
    if CERTIFICATE.fullmatch(digest) is None:
        raise WrongUse(f"{text!r} is not the SHA-256 of a certificate (64 hexadecimal digits)")
    return digest
