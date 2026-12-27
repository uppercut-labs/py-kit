"""Read what a Mach-O file says about itself, on any system: architectures, oldest macOS, libraries and search paths."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from .errors import BundleError

if TYPE_CHECKING:
    from typing import TypeAlias

Kind: TypeAlias = Literal["executable", "library", "other"]
Version: TypeAlias = tuple[int, int, int]

_KINDS: Final[dict[int, Kind]] = {2: "executable", 6: "library", 8: "library"}
_THIN: Final[dict[bytes, tuple[str, int]]] = {
    b"\xcf\xfa\xed\xfe": ("<", 32),
    b"\xce\xfa\xed\xfe": ("<", 28),
}
_FAT: Final[dict[bytes, tuple[str, int]]] = {
    b"\xca\xfe\xba\xbe": (">IIIII", 20),
    b"\xca\xfe\xba\xbf": (">IIQQII", 32),
}
_FEWEST_JAVA_VERSION: Final[int] = 40  # a Java class starts with the same four bytes, and then has its version
_ARCHITECTURES: Final[dict[int, str]] = {0x01000007: "x86_64", 0x0100000C: "arm64", 7: "i386"}
_ARM64_TYPES: Final[dict[int, str]] = {0: "arm64", 1: "arm64", 2: "arm64e", 3: "arm64.x1", 4: "arm64.x2", 12: "arm64e.x1"}
_LOAD_LIBRARY: Final[frozenset[int]] = frozenset({0xC, 0x8000001F, 0x20, 0x80000023})
_LOAD_WEAK_LIBRARY: Final[int] = 0x80000018
_LIBRARY_ID: Final[int] = 0xD
_SEARCH_PATH: Final[int] = 0x8000001C
_OLDEST_MACOS: Final[int] = 0x24
_BUILD_VERSION: Final[int] = 0x32
_MACOS: Final[int] = 1
_FIRST_ARM_MACOS: Final[Version] = (11, 0, 0)


@dataclass(frozen=True)
class MachO:
    """One file, with the parts of a universal file added together."""

    kind: Kind
    architectures: tuple[str, ...]
    minimum_macos: Version | None
    """The highest one of its architectures, or None when the file does not say. The first macOS with Apple's chips is 11,
    so 11.0 of the arm64 part says nothing about an Intel Mac, and does not count beside another part."""
    libraries: tuple[str, ...]
    """What it links, as written in the file. Its own name is not among them."""
    optional_libraries: tuple[str, ...]
    """The part of `libraries` that may be missing when it runs."""
    search_paths: tuple[str, ...]
    install_name: str | None


def read_macho(path: Path) -> MachO | None:
    """The file's contents, or None when it is not Mach-O. A damaged one is an error."""
    data: bytes = path.read_bytes()
    magic: bytes = data[:4]
    try:
        if magic in _THIN:
            return _read_thin(data)
        if magic in _FAT and struct.unpack_from(">I", data, 4)[0] < _FEWEST_JAVA_VERSION:
            return _join([_read_thin(data[start : start + size]) for start, size in _fat_parts(data, magic)])
    except (struct.error, KeyError, ValueError) as error:
        raise BundleError(f"{path} is a damaged or unfinished Mach-O file") from error
    return None


def version_text(version: Version) -> str:
    """`13.0`, or `13.0.1` when the last number says something."""
    major, minor, patch = version
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


def _fat_parts(data: bytes, magic: bytes) -> list[tuple[int, int]]:
    layout, size = _FAT[magic]
    count: int = struct.unpack_from(">I", data, 4)[0]
    parts: list[tuple[int, int]] = []
    for index in range(count):
        entry: tuple[int, ...] = struct.unpack_from(layout, data, 8 + index * size)
        start, length = entry[2], entry[3]
        if start + length > len(data):
            raise ValueError("a part ends after the file")
        parts.append((start, length))
    return parts


def _read_thin(data: bytes) -> MachO:
    order, header = _THIN[data[:4]]
    cpu, sub_type, file_type, commands, commands_size = struct.unpack_from(f"{order}IIIII", data, 4)
    if header + commands_size > len(data):
        raise ValueError("the load commands end after the file")
    architecture: str = _ARCHITECTURES.get(cpu, f"cpu-{cpu:x}")
    if architecture == "arm64":
        architecture = _ARM64_TYPES.get(sub_type & 0xFFFFFF, f"arm64-type-{sub_type & 0xFFFFFF}")
    libraries: list[str] = []
    optional: list[str] = []
    search_paths: list[str] = []
    install_name: str | None = None
    minimum: Version | None = None
    at: int = header
    for _ in range(commands):
        command, size = struct.unpack_from(f"{order}II", data, at)
        if size < 8 or at + size > header + commands_size:
            raise ValueError("a load command has an impossible size")
        body: bytes = data[at : at + size]
        if command in _LOAD_LIBRARY or command == _LOAD_WEAK_LIBRARY:
            libraries.append(_text(body, order))
            if command == _LOAD_WEAK_LIBRARY:
                optional.append(libraries[-1])
        elif command == _LIBRARY_ID:
            install_name = _text(body, order)
        elif command == _SEARCH_PATH:
            search_paths.append(_text(body, order))
        elif command == _OLDEST_MACOS:
            minimum = _version(struct.unpack_from(f"{order}I", body, 8)[0])
        elif command == _BUILD_VERSION and struct.unpack_from(f"{order}I", body, 8)[0] == _MACOS:
            minimum = _version(struct.unpack_from(f"{order}I", body, 12)[0])
        at += size
    return MachO(
        _KINDS.get(file_type, "other"),
        (architecture,),
        minimum,
        tuple(libraries),
        tuple(optional),
        tuple(search_paths),
        install_name,
    )


def _text(body: bytes, order: str) -> str:
    offset: int = struct.unpack_from(f"{order}I", body, 8)[0]
    return body[offset:].split(b"\0", 1)[0].decode("utf-8")


def _version(packed: int) -> Version:
    return packed >> 16, packed >> 8 & 0xFF, packed & 0xFF


def _join(parts: list[MachO]) -> MachO:
    if not parts:
        raise ValueError("a universal file without parts")
    minimums: list[Version] = [part.minimum_macos for part in parts if part.minimum_macos is not None]
    beside_first_arm: list[Version] = [
        part.minimum_macos
        for part in parts
        if part.minimum_macos is not None
        and not (part.architectures[0].startswith("arm64") and part.minimum_macos <= _FIRST_ARM_MACOS)
    ]
    return MachO(
        parts[0].kind,
        tuple(name for part in parts for name in part.architectures),
        max(beside_first_arm or minimums) if minimums else None,
        tuple(dict.fromkeys(name for part in parts for name in part.libraries)),
        tuple(dict.fromkeys(name for part in parts for name in part.optional_libraries)),
        tuple(dict.fromkeys(name for part in parts for name in part.search_paths)),
        parts[0].install_name,
    )
