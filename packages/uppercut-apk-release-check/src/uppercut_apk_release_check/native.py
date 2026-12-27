"""The native libraries in an APK, and whether a phone can load them from memory pages of a given size."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Final

from uppercut_apk_release_check.archive import ApkUnreadable, Archive, Entry

ELF_MAGIC: Final[bytes] = b"\x7fELF"
LOADED_SEGMENT: Final[int] = 1
# Only 64-bit phones run with pages larger than this.
SMALL_PAGE: Final[int] = 4096


@dataclass(frozen=True)
class Library:
    """One `.so` file. `segment_alignment` is the smallest alignment its loaded parts ask for."""

    path: str
    abi: str
    is_stored: bool
    data_offset: int
    is_64_bit: bool
    segment_alignment: int


def read_libraries(archive: Archive) -> tuple[Library, ...]:
    """Every library under `lib/`, in the order of the zip directory."""
    return tuple(
        _read_library(archive, entry)
        for entry in archive.entries
        if entry.name.startswith("lib/")
        and entry.name.count("/") == 2
        and entry.name.endswith(".so")
    )


def library_problems(
    libraries: tuple[Library, ...], *, page_size: int, extracts_native_libs: bool
) -> tuple[str, ...]:
    """Why a phone with memory pages of `page_size` bytes could not load each library."""
    problems: list[str] = []
    for library in libraries:
        needed: int = page_size if library.is_64_bit else SMALL_PAGE
        if not library.is_stored and not extracts_native_libs:
            problems.append(f"{library.path} is compressed, and the manifest forbids unpacking it")
        if library.is_stored and library.data_offset % needed != 0:
            problems.append(f"{library.path} does not start at a multiple of {needed} bytes")
        if library.segment_alignment == 0 or library.segment_alignment % needed != 0:
            problems.append(
                f"{library.path} was linked for pages of {library.segment_alignment} bytes,"
                f" not {needed}"
            )
    return tuple(problems)


def _read_library(archive: Archive, entry: Entry) -> Library:
    content: bytes = archive.read(entry.name)
    is_64_bit: bool = content[4:5] == b"\x02"
    try:
        alignment: int = _segment_alignment(content, is_64_bit)
    except struct.error as error:
        raise ApkUnreadable(f"{entry.name} is cut short") from error
    return Library(
        path=entry.name,
        abi=entry.name.split("/")[1],
        is_stored=entry.is_stored,
        data_offset=entry.data_offset,
        is_64_bit=is_64_bit,
        segment_alignment=alignment,
    )


def _segment_alignment(content: bytes, is_64_bit: bool) -> int:
    if content[:4] != ELF_MAGIC or content[5:6] != b"\x01":
        raise ApkUnreadable("a file in lib/ is not an Android library")
    table: int
    width: int
    count: int
    if is_64_bit:
        table = struct.unpack_from("<Q", content, 32)[0]
        width, count = struct.unpack_from("<HH", content, 54)
    else:
        table = struct.unpack_from("<I", content, 28)[0]
        width, count = struct.unpack_from("<HH", content, 42)
    alignments: list[int] = []
    for index in range(count):
        start: int = table + index * width
        if struct.unpack_from("<I", content, start)[0] == LOADED_SEGMENT:
            field: tuple[str, int] = ("<Q", start + 48) if is_64_bit else ("<I", start + 28)
            alignments.append(struct.unpack_from(field[0], content, field[1])[0])
    if not alignments:
        raise ApkUnreadable("a file in lib/ has nothing for Android to load")
    return min(alignments)
