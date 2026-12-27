"""The facts of one APK, and the findings when they are held against what was meant."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TypeAlias

from uppercut_apk_release_check.archive import Archive, Entry, open_archive
from uppercut_apk_release_check.manifest import Manifest, parse_manifest
from uppercut_apk_release_check.native import Library, library_problems, read_libraries
from uppercut_apk_release_check.signature import Signatures, read_signatures

LARGE_PAGE: Final[int] = 16384
# Phones below this version look only at the v1 signature.
FIRST_SDK_WITH_V2: Final[int] = 24
FIRST_SDK_WITH_V3: Final[int] = 28
# An app for this version or later must keep its resource table uncompressed and aligned.
FIRST_SDK_WITH_MAPPED_RESOURCES: Final[int] = 30
RESOURCE_TABLE: Final[str] = "resources.arsc"

Verdict: TypeAlias = Literal["ok", "FAIL"]


@dataclass(frozen=True)
class ApkFacts:
    """What an APK is, read from the file alone."""

    file_name: str
    size: int
    sha256: str
    manifest: Manifest
    signatures: Signatures
    libraries: tuple[Library, ...]
    is_resource_table_mappable: bool

    @property
    def abis(self) -> tuple[str, ...]:
        """The processor types it has libraries for. Empty when it has none and runs on all."""
        return tuple(sorted({library.abi for library in self.libraries}))

    @property
    def certificates(self) -> tuple[str, ...]:
        """The SHA-256 of each certificate that signed it."""
        return tuple(sorted({signer.certificate_sha256 for signer in self.signatures.signers}))


@dataclass(frozen=True)
class Expected:
    """What the release must be. None leaves a fact unchecked.

    `newer_than` is the version code of the release before it, and None only for the first one.
    `permissions` is the whole list, so one that a library adds is noticed.
    """

    package: str
    certificates: tuple[str, ...]
    newer_than: int | None
    min_sdk: int | None = None
    target_sdk: int | None = None
    permissions: tuple[str, ...] | None = None
    features: tuple[str, ...] = ()
    abis: tuple[str, ...] | None = None
    max_bytes: int | None = None
    page_size: int = LARGE_PAGE
    allow_debuggable: bool = False


@dataclass(frozen=True)
class Finding:
    """The verdict on one fact, in words for a person."""

    subject: str
    verdict: Verdict
    detail: str


def read_apk(path: Path) -> ApkFacts:
    """Reads everything a check needs from the file, or raises ApkUnreadable."""
    archive: Archive
    with open_archive(path) as archive:
        return ApkFacts(
            file_name=path.name,
            size=archive.sections.file_size,
            sha256=hashlib.sha256(archive.data).hexdigest(),
            manifest=parse_manifest(archive.read("AndroidManifest.xml")),
            signatures=read_signatures(archive),
            libraries=read_libraries(archive),
            is_resource_table_mappable=all(
                _is_mappable(entry) for entry in archive.entries if entry.name == RESOURCE_TABLE
            ),
        )


def check_apk(facts: ApkFacts, expected: Expected) -> tuple[Finding, ...]:
    """Every finding, passes too, so a log shows what was looked at."""
    manifest: Manifest = facts.manifest
    findings: list[Finding] = [
        _equal("package", manifest.package, expected.package),
        _version(manifest, expected.newer_than),
        _signature(facts.signatures, manifest),
        _certificate(facts, expected.certificates),
        _build(manifest, allow_debuggable=expected.allow_debuggable),
        _finding(
            "pages",
            library_problems(
                facts.libraries,
                page_size=expected.page_size,
                extracts_native_libs=manifest.extracts_native_libs,
            ),
            _libraries_text(facts.libraries, expected.page_size),
        ),
        _resources(facts),
    ]
    if expected.min_sdk is not None:
        findings.append(_equal("min SDK", manifest.min_sdk, expected.min_sdk))
    if expected.target_sdk is not None:
        findings.append(_equal("target SDK", manifest.target_sdk, expected.target_sdk))
    if expected.permissions is not None:
        findings.append(_permissions(manifest.permissions, expected.permissions))
    if expected.features:
        findings.append(_features(manifest.features, expected.features))
    if expected.abis is not None:
        findings.append(
            _equal("processors", _listed(facts.abis), _listed(tuple(sorted(expected.abis))))
        )
    if expected.max_bytes is not None:
        findings.append(_size(facts.size, expected.max_bytes))
    return tuple(findings)


def _is_mappable(entry: Entry) -> bool:
    return entry.is_stored and entry.data_offset % 4 == 0


def _finding(subject: str, problems: tuple[str, ...], detail: str) -> Finding:
    if problems:
        return Finding(subject, "FAIL", "; ".join(problems))
    return Finding(subject, "ok", detail)


def _equal(subject: str, found: str | int, expected: str | int) -> Finding:
    problems: tuple[str, ...] = () if found == expected else (f"{found}, not {expected}",)
    return _finding(subject, problems, str(found))


def _version(manifest: Manifest, newer_than: int | None) -> Finding:
    if manifest.version_code is None:
        return Finding("version", "FAIL", "the APK has no version code")
    label: str = f"{manifest.version_code} ({manifest.version_name or 'no name'})"
    if not manifest.version_name:
        return Finding("version", "FAIL", f"{label}: the APK has no version name")
    if newer_than is None:
        return Finding("version", "ok", f"{label}, the first release")
    if manifest.version_code <= newer_than:
        return Finding("version", "FAIL", f"{label} is not newer than {newer_than}")
    return Finding("version", "ok", f"{label}, after {newer_than}")


def _signature(signatures: Signatures, manifest: Manifest) -> Finding:
    problems: list[str] = list(signatures.problems)
    schemes: list[str] = [signer.scheme for signer in signatures.signers]
    if not schemes and not problems:
        problems.append(
            "only the old v1 signature: sign it with v2 as well"
            if signatures.has_v1
            else "it is not signed"
        )
    if schemes.count("v2") > 1:
        problems.append(f"{schemes.count('v2')} signers, not 1")
    if manifest.min_sdk < FIRST_SDK_WITH_V2 and not signatures.has_v1:
        problems.append(
            f"no v1 signature, which a phone needs below API {FIRST_SDK_WITH_V2}"
            f" (the app allows API {manifest.min_sdk})"
        )
    elif schemes and "v2" not in schemes and manifest.min_sdk < FIRST_SDK_WITH_V3:
        problems.append(
            f"no v2 signature, which a phone needs below API {FIRST_SDK_WITH_V3}"
            f" (the app allows API {manifest.min_sdk})"
        )
    return _finding("signature", tuple(problems), " and ".join(dict.fromkeys(schemes)))


def _certificate(facts: ApkFacts, expected: tuple[str, ...]) -> Finding:
    strangers: tuple[str, ...] = tuple(
        f"signed by {digest}, which is not the release key"
        for digest in facts.certificates
        if digest not in expected
    )
    if not facts.certificates:
        strangers = ("no signature proves a certificate",)
    return _finding("certificate", strangers, _listed(facts.certificates))


def _build(manifest: Manifest, *, allow_debuggable: bool) -> Finding:
    problems: list[str] = []
    if manifest.is_debuggable and not allow_debuggable:
        problems.append("debuggable, so anyone with a cable can read the app's data")
    if manifest.is_test_only:
        problems.append("marked for tests only, so a phone refuses a normal install")
    if manifest.needs_splits:
        problems.append("the first part of a split app, which does not install without the others")
    if manifest.split is not None:
        problems.append(f"only the part '{manifest.split}' of an app, which does not install alone")
    return _finding(
        "build", tuple(problems), "debuggable, as allowed" if manifest.is_debuggable else "release"
    )


def _resources(facts: ApkFacts) -> Finding:
    must_map: bool = facts.manifest.target_sdk >= FIRST_SDK_WITH_MAPPED_RESOURCES
    problems: tuple[str, ...] = ()
    if must_map and not facts.is_resource_table_mappable:
        problems = (
            f"{RESOURCE_TABLE} is compressed or not aligned to 4 bytes, and Android 11 refuses that",
        )
    return _finding("resources", problems, "stored as Android needs them")


def _permissions(found: tuple[str, ...], expected: tuple[str, ...]) -> Finding:
    problems: list[str] = []
    added: list[str] = [name for name in found if name not in expected]
    missing: list[str] = [name for name in expected if name not in found]
    if added:
        problems.append(f"not expected: {', '.join(added)}")
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    return _finding("permissions", tuple(problems), f"all {len(found)} expected")


def _features(found: tuple[str, ...], expected: tuple[str, ...]) -> Finding:
    missing: list[str] = [name for name in expected if name not in found]
    problems: tuple[str, ...] = (f"missing: {', '.join(missing)}",) if missing else ()
    return _finding("features", problems, _listed(expected))


def _size(size: int, limit: int) -> Finding:
    problems: tuple[str, ...] = (
        (f"{size} bytes, over the limit of {limit}",) if size > limit else ()
    )
    return _finding("size", problems, f"{size} bytes, limit {limit}")


def _libraries_text(libraries: tuple[Library, ...], page_size: int) -> str:
    if not libraries:
        return "no native libraries"
    return f"native libraries: {len(libraries)}, for pages of {page_size} bytes"


def _listed(values: tuple[str, ...]) -> str:
    return ", ".join(values) or "none"
