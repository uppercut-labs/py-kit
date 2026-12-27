"""Reads Mach-O files: architectures, platform, minimum system, linked libraries, entitlements and signature."""

from __future__ import annotations

import plistlib
import struct
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

FAT_MAGICS: Final[Mapping[int, str]] = {0xCAFEBABE: ">5I", 0xCAFEBABF: ">2I2Q2I"}
THIN_MAGICS: Final[Mapping[bytes, int]] = {b"\xcf\xfa\xed\xfe": 32, b"\xce\xfa\xed\xfe": 28}
MOST_SLICES: Final[int] = 30  # A Java class starts with the same four bytes as a universal file, but then has a big number.

ARM_64: Final[int] = 0x0100000C
KNOWN_CPUS: Final[Mapping[tuple[int, int], str]] = {
    **{(ARM_64, 2): "arm64e", (ARM_64, 3): "arm64.x1", (ARM_64, 4): "arm64.x2", (ARM_64, 12): "arm64e.x1"},
    (0x01000007, 8): "x86_64h",
    (12, 9): "armv7",
    (12, 11): "armv7s",
    (12, 12): "armv7k",
}
PLAIN_ARM_64: Final[frozenset[int]] = frozenset({0, 1})
CPU_FAMILIES: Final[Mapping[int, str]] = {ARM_64: "arm64", 0x0200000C: "arm64_32", 0x01000007: "x86_64", 7: "i386", 12: "arm"}
PLATFORMS: Final[Mapping[int, str]] = {
    **{1: "macOS", 2: "iOS", 3: "tvOS", 4: "watchOS", 5: "bridgeOS", 6: "macCatalyst", 10: "driverKit", 11: "visionOS"},
    **{7: "iOS simulator", 8: "tvOS simulator", 9: "watchOS simulator", 12: "visionOS simulator"},
}
OLD_VERSION_COMMANDS: Final[Mapping[int, str]] = {0x24: "macOS", 0x25: "iOS", 0x2F: "tvOS", 0x30: "watchOS"}
KINDS: Final[Mapping[int, str]] = {2: "program", 6: "library", 8: "plug-in"}

LC_SEGMENT: Final[int] = 0x1
LC_SEGMENT_64: Final[int] = 0x19
LC_CODE_SIGNATURE: Final[int] = 0x1D
LC_BUILD_VERSION: Final[int] = 0x32
LC_RPATH: Final[int] = 0x8000001C
LC_LOAD_WEAK_DYLIB: Final[int] = 0x80000018
LC_LOADS: Final[frozenset[int]] = frozenset({0xC, 0x20, 0x8000001F, 0x80000023, LC_LOAD_WEAK_DYLIB})

SUPER_BLOB: Final[int] = 0xFADE0CC0
CODE_DIRECTORY: Final[int] = 0xFADE0C02
ENTITLEMENTS: Final[int] = 0xFADE7171
CERTIFICATES: Final[int] = 0xFADE0B01
RUNTIME_FLAG: Final[int] = 0x10000
TEAM_SINCE: Final[int] = 0x20200


class MachOError(ValueError):
    """The file starts like a Mach-O file, but is cut off or broken."""


@dataclass(frozen=True)
class Library:
    """A library the file loads. A weak one may be missing."""

    path: str
    weak: bool


@dataclass(frozen=True)
class Signature:
    """The code signature. `kind` is "team" when certificates are in it, and "ad hoc" when not."""

    kind: str
    identifier: str
    team: str | None
    hardened_runtime: bool


@dataclass(frozen=True)
class Slice:
    """The part of a Mach-O file for one architecture."""

    architecture: str
    kind: str
    platform: str
    minimum_os: tuple[int, ...]
    sdk: tuple[int, ...]
    libraries: tuple[Library, ...]
    search_paths: tuple[str, ...]
    signature: Signature | None
    entitlements: Mapping[str, object]


def is_macho(start: bytes) -> bool:
    """Whether these first eight bytes belong to a Mach-O file."""
    if start[:4] in THIN_MAGICS:
        return True
    return len(start) >= 8 and int.from_bytes(start[:4], "big") in FAT_MAGICS and 0 < int.from_bytes(start[4:8], "big") <= MOST_SLICES


def read_macho(data: bytes) -> tuple[Slice, ...]:
    """Every architecture in the file."""
    try:
        return tuple(_read_slice(part) for part in _parts(data))
    except (struct.error, IndexError, UnicodeDecodeError, plistlib.InvalidFileException, ValueError) as error:
        raise MachOError(f"a broken Mach-O file: {error}") from error


def _parts(data: bytes) -> Iterator[bytes]:
    layout: str | None = FAT_MAGICS.get(int.from_bytes(data[:4], "big"))
    if layout is None:
        yield data
        return
    count: int = int.from_bytes(data[4:8], "big")
    for index in range(count):
        fields: tuple[int, ...] = struct.unpack_from(layout, data, 8 + index * struct.calcsize(layout))
        offset, size = fields[2], fields[3]
        if size == 0 or offset + size > len(data):
            raise ValueError("an architecture lies outside the file")
        yield data[offset : offset + size]


def _read_slice(data: bytes) -> Slice:
    header: int | None = THIN_MAGICS.get(data[:4])
    if header is None:
        raise ValueError("an architecture has no Mach-O header")
    cpu, subtype, file_type, _, commands_size = struct.unpack_from("<5I", data, 4)
    if header + commands_size > len(data):
        raise ValueError("the load commands are cut off")
    platform, minimum, sdk = "unknown", 0, 0
    libraries: list[Library] = []
    search_paths: list[str] = []
    signature: Signature | None = None
    entitlements: Mapping[str, object] = {}
    simulated: Mapping[str, object] | None = None
    for command, body in _commands(data[header : header + commands_size]):
        if command in LC_LOADS:
            libraries.append(Library(_string_at(body, struct.unpack_from("<I", body, 8)[0]), command == LC_LOAD_WEAK_DYLIB))
        elif command == LC_RPATH:
            search_paths.append(_string_at(body, struct.unpack_from("<I", body, 8)[0]))
        elif command == LC_BUILD_VERSION:
            number, minimum, sdk = struct.unpack_from("<3I", body, 8)
            platform = PLATFORMS.get(number, f"platform {number}")
        elif command in OLD_VERSION_COMMANDS:
            platform = OLD_VERSION_COMMANDS[command]
            minimum, sdk = struct.unpack_from("<2I", body, 8)
        elif command == LC_CODE_SIGNATURE:
            offset, size = struct.unpack_from("<2I", body, 8)
            if offset + size > len(data):
                raise ValueError("the signature lies outside the file")
            signature, entitlements = _read_signature(data[offset : offset + size])
        elif command in (LC_SEGMENT, LC_SEGMENT_64):
            begins, length = struct.unpack_from("<2Q", body, 40) if command == LC_SEGMENT_64 else struct.unpack_from("<2I", body, 32)
            if begins + length > len(data):
                raise ValueError("the file is cut off")
            section: bytes | None = _entitlements_section(body, data, wide=command == LC_SEGMENT_64)
            simulated = _plist(section) if section is not None else simulated
    # A simulator does not check signatures, so Xcode keeps the real entitlements of such a build in a section.
    chosen: Mapping[str, object] = simulated if simulated is not None and platform.endswith("simulator") else entitlements
    return Slice(
        architecture=_architecture(cpu, subtype & 0xFFFFFF),
        kind=KINDS.get(file_type, f"file type {file_type}"),
        platform=platform,
        minimum_os=_version(minimum),
        sdk=_version(sdk),
        libraries=tuple(libraries),
        search_paths=tuple(search_paths),
        signature=signature,
        entitlements=chosen,
    )


def _commands(area: bytes) -> Iterator[tuple[int, bytes]]:
    position: int = 0
    while position < len(area):
        command, size = struct.unpack_from("<2I", area, position)
        if size < 8 or position + size > len(area):
            raise ValueError("a load command has a wrong length")
        yield command, area[position : position + size]
        position += size


def _architecture(cpu: int, subtype: int) -> str:
    if cpu == ARM_64 and (cpu, subtype) not in KNOWN_CPUS and subtype not in PLAIN_ARM_64:
        return f"arm64 of type {subtype}"  # Newer than this package. Not plain arm64, or the app would seem to have it twice.
    return KNOWN_CPUS.get((cpu, subtype)) or CPU_FAMILIES.get(cpu, f"cpu {cpu}")


def _version(packed: int) -> tuple[int, ...]:
    major, minor, patch = packed >> 16, packed >> 8 & 0xFF, packed & 0xFF
    return (major, minor, patch) if patch else (major, minor)


def _string_at(body: bytes, offset: int) -> str:
    return body[offset:].split(b"\0", 1)[0].decode("utf-8")


def _entitlements_section(body: bytes, data: bytes, wide: bool) -> bytes | None:
    """The bytes of __TEXT,__entitlements when this segment has it."""
    count: int = struct.unpack_from("<I", body, 64 if wide else 48)[0]
    first, length = (72, 80) if wide else (56, 68)
    for index in range(count):
        at: int = first + index * length
        if body[at : at + 16].rstrip(b"\0") != b"__entitlements":
            continue
        size, offset = struct.unpack_from("<QI", body, at + 40) if wide else struct.unpack_from("<2I", body, at + 36)
        return data[offset : offset + size]
    return None


def _read_signature(blob: bytes) -> tuple[Signature, Mapping[str, object]]:
    """The signature is a list of blobs. All numbers in it have the big end first."""
    if struct.unpack_from(">I", blob)[0] != SUPER_BLOB:
        raise ValueError("the signature has an unknown form")
    parts: dict[int, bytes] = {}
    for index in range(struct.unpack_from(">I", blob, 8)[0]):
        offset: int = struct.unpack_from(">I", blob, 16 + index * 8)[0]
        magic, size = struct.unpack_from(">2I", blob, offset)
        parts.setdefault(magic, blob[offset : offset + size])
    directory: bytes = parts.get(CODE_DIRECTORY, b"")
    _, _, version, flags, _, identifier_at = struct.unpack_from(">6I", directory)
    team_at: int = struct.unpack_from(">I", directory, 48)[0] if version >= TEAM_SINCE else 0
    signature: Signature = Signature(
        kind="team" if len(parts.get(CERTIFICATES, b"")) > 8 else "ad hoc",
        identifier=_string_at(directory, identifier_at),
        team=_string_at(directory, team_at) if team_at else None,
        hardened_runtime=bool(flags & RUNTIME_FLAG),
    )
    written: bytes = parts.get(ENTITLEMENTS, b"")[8:]
    return signature, _plist(written) if written else {}


def _plist(data: bytes) -> Mapping[str, object]:
    # Signing copies the entitlements file as it is, also with spaces in front, which plistlib does not take.
    value: object = plistlib.loads(data.rstrip(b"\0").lstrip())
    if not isinstance(value, dict):
        raise ValueError("the entitlements are not a dictionary")
    return value


def architectures(slices: Sequence[Slice]) -> tuple[str, ...]:
    """The architectures, sorted."""
    return tuple(sorted(part.architecture for part in slices))
