"""An APK as a file: its zip directory, where each entry's bytes start, and its signing block."""

from __future__ import annotations

import mmap
import struct
import zipfile
import zlib
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

END_RECORD_MAGIC: Final[bytes] = b"PK\x05\x06"
END_RECORD_SIZE: Final[int] = 22
LONGEST_COMMENT: Final[int] = 0xFFFF
LOCAL_HEADER_SIZE: Final[int] = 30
LOCAL_HEADER_MAGIC: Final[bytes] = b"PK\x03\x04"
SIGNING_BLOCK_MAGIC: Final[bytes] = b"APK Sig Block 42"
# The block ends with its own length once more (8 bytes) and the magic (16 bytes).
SIGNING_BLOCK_FOOTER_SIZE: Final[int] = 24


class ApkUnreadable(Exception):
    """The file is not an APK, or is cut short, so nothing about it could be decided."""


@dataclass(frozen=True)
class Entry:
    """One file inside the APK."""

    name: str
    is_stored: bool
    data_offset: int
    size: int


@dataclass(frozen=True)
class Sections:
    """The byte ranges the signature covers. The signing block is between the first two."""

    block_start: int
    directory_start: int
    end_record_start: int
    file_size: int


class Archive:
    """An open APK. Use `open_archive`, which closes it."""

    def __init__(self, data: mmap.mmap, zipped: zipfile.ZipFile) -> None:
        self.data: mmap.mmap = data
        self._zipped: zipfile.ZipFile = zipped
        end_record_start: int = _find_end_record(data)
        directory_size: int
        directory_start: int
        directory_size, directory_start = struct.unpack_from("<II", data, end_record_start + 12)
        if directory_start + directory_size != end_record_start:
            raise ApkUnreadable("the zip directory is not where the end of the file says it is")
        self.signing_blocks: dict[int, bytes]
        block_start: int
        block_start, self.signing_blocks = _read_signing_block(data, directory_start)
        self.sections: Sections = Sections(
            block_start, directory_start, end_record_start, len(data)
        )
        self.entries: tuple[Entry, ...] = tuple(
            _entry(data, information) for information in zipped.infolist()
        )
        counts: Counter[str] = Counter(entry.name for entry in self.entries)
        repeated: list[str] = sorted(name for name, count in counts.items() if count > 1)
        if repeated:
            raise ApkUnreadable(f"two entries are both named {repeated[0]}, which Android refuses")

    def read(self, name: str) -> bytes:
        """The unpacked bytes of one entry."""
        try:
            return self._zipped.read(name)
        except KeyError as error:
            raise ApkUnreadable(f"there is no {name} in it") from error
        except (
            zipfile.BadZipFile,
            zlib.error,
            NotImplementedError,
            EOFError,
            RuntimeError,
        ) as error:
            raise ApkUnreadable(f"{name} could not be unpacked: {error}") from error


@contextmanager
def open_archive(path: Path) -> Iterator[Archive]:
    """Opens `path` as an APK, or raises ApkUnreadable saying why it is not one."""
    with ExitStack() as opened:
        try:
            file: BinaryIO = opened.enter_context(path.open("rb"))
            if path.stat().st_size == 0:
                raise ApkUnreadable("the file is empty")
            data: mmap.mmap = opened.enter_context(
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
            )
            archive: Archive = Archive(data, opened.enter_context(zipfile.ZipFile(file)))
        except OSError as error:
            raise ApkUnreadable(error.strerror or str(error)) from error
        except (zipfile.BadZipFile, struct.error) as error:
            raise ApkUnreadable("it is not a complete zip file") from error
        except (UnicodeDecodeError, NotImplementedError) as error:
            raise ApkUnreadable(f"its zip directory is damaged: {error}") from error
        yield archive


def _find_end_record(data: mmap.mmap) -> int:
    lowest: int = max(0, len(data) - END_RECORD_SIZE - LONGEST_COMMENT)
    position: int = data.rfind(END_RECORD_MAGIC, lowest)
    while position >= 0:
        if position + END_RECORD_SIZE <= len(data):
            comment_size: int = struct.unpack_from("<H", data, position + 20)[0]
            if position + END_RECORD_SIZE + comment_size == len(data):
                return position
        position = data.rfind(END_RECORD_MAGIC, lowest, position)
    raise ApkUnreadable("it is not a complete zip file")


def _read_signing_block(data: mmap.mmap, directory_start: int) -> tuple[int, dict[int, bytes]]:
    """Where the APK Signing Block starts and what it holds, by id. Empty when there is none."""
    footer: int = directory_start - SIGNING_BLOCK_FOOTER_SIZE
    if footer < 8 or data[footer + 8 : directory_start] != SIGNING_BLOCK_MAGIC:
        return directory_start, {}
    size: int = struct.unpack_from("<Q", data, footer)[0]
    start: int = directory_start - size - 8
    if start < 0 or struct.unpack_from("<Q", data, start)[0] != size:
        raise ApkUnreadable("its signing block is damaged")
    blocks: dict[int, bytes] = {}
    position: int = start + 8
    while position < footer:
        length: int
        identifier: int
        length, identifier = struct.unpack_from("<QI", data, position)
        end: int = position + 8 + length
        if length < 4 or end > footer:
            raise ApkUnreadable("its signing block is damaged")
        if identifier in blocks:
            raise ApkUnreadable("its signing block holds the same signature scheme twice")
        blocks[identifier] = data[position + 12 : end]
        position = end
    return start, blocks


def _entry(data: mmap.mmap, information: zipfile.ZipInfo) -> Entry:
    offset: int = information.header_offset
    if data[offset : offset + 4] != LOCAL_HEADER_MAGIC:
        raise ApkUnreadable(f"the entry {information.filename} is not where the directory says")
    name_size: int
    extra_size: int
    name_size, extra_size = struct.unpack_from("<HH", data, offset + 26)
    return Entry(
        name=information.filename,
        is_stored=information.compress_type == zipfile.ZIP_STORED,
        data_offset=offset + LOCAL_HEADER_SIZE + name_size + extra_size,
        size=information.file_size,
    )
