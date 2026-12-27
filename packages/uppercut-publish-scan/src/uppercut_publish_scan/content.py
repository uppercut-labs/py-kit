"""Turn a file into the texts worth searching: its lines, the readable parts of a binary, and what an archive holds."""

from __future__ import annotations

import bz2
import gzip
import io
import itertools
import lzma
import re
import tarfile
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import IO, Final, Literal, TypeAlias

MAX_UNPACKED_BYTES: Final[int] = 1 << 30
"""A packed file that grows past this is reported as unread, not opened in memory."""

MAX_DEPTH: Final[int] = 8
TEXT_HEAD: Final[int] = 1 << 12
"""A file with a zero byte only after this many bytes may be a text with a stray one, so its lines are read too."""

WINDOW: Final[int] = 1 << 24
OVERLAP: Final[int] = 1 << 12

TextKind: TypeAlias = Literal["lines", "raw", "readable"]
"""`lines` has line numbers. `raw` is a binary's own bytes, where short text turns up by chance. `readable` is only its longer readable runs."""


@dataclass(frozen=True)
class Text:
    """One text to search."""

    kind: TextKind
    text: str


PieceKind: TypeAlias = Literal["file", "folder", "note"]
"""A `folder` has only a name to look at. A `note` is text an archive keeps outside its files."""


@dataclass(frozen=True)
class Piece:
    """A file, or part of an archive. `label` is what to print; `path` is its own path, which globs match."""

    label: str
    path: str
    data: bytes
    kind: PieceKind = "file"


@dataclass(frozen=True)
class Unread:
    """Something that is there and could not be searched."""

    label: str
    path: str
    reason: str


Content: TypeAlias = Piece | Unread

PNG: Final[bytes] = b"\x89PNG\r\n\x1a\n"
CLOSED_FORMATS: Final[tuple[tuple[bytes, str], ...]] = (
    (b"7z\xbc\xaf\x27\x1c", "a 7z archive"),
    (b"Rar!\x1a\x07", "a RAR archive"),
    (b"\x28\xb5\x2f\xfd", "a Zstandard file"),
    (b"\x04\x22\x4d\x18", "an LZ4 file"),
)
# Brotli has no mark of its own at the start, so the name has to say it.
BROTLI_NAME: Final[re.Pattern[str]] = re.compile(r"\.br$", re.IGNORECASE)
BYTE_ORDER_MARKS: Final[tuple[tuple[bytes, str], ...]] = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
)
# UTF-16 text as a program or a resource file stores it: every other byte is zero, in either byte order.
WIDE_RUN: Final[re.Pattern[bytes]] = re.compile(rb"(?:[\x20-\x7e\xa0-\xff]\x00){4,}|(?:\x00[\x20-\x7e\xa0-\xff]){4,}")
READABLE_RUN: Final[re.Pattern[str]] = re.compile(r"[\t\x20-\x7e]{10,}")


def texts(data: bytes, *, beyond_ascii: bool = False) -> Iterator[Text]:
    """The texts of one file. `beyond_ascii` also reads a binary as UTF-8, which only a word such as `Müller` needs."""
    for mark, encoding in BYTE_ORDER_MARKS:
        if data.startswith(mark):
            try:
                yield Text("lines", data.decode(encoding))
                return
            except UnicodeDecodeError:
                break  # some other kind of file that happens to start with these bytes
    if b"\0" not in data:
        try:
            yield Text("lines", data.decode("utf-8"))
        except UnicodeDecodeError:
            # Not one encoding for certain, so both readings are searched.
            yield Text("lines", data.decode("utf-8", "replace"))
            yield Text("lines", data.decode("latin-1"))
        return
    if b"\0" not in data[:TEXT_HEAD]:
        yield Text("lines", data.decode("utf-8", "replace"))
    extra: bytes = png_text(data) if data.startswith(PNG) else b""
    yield from _binary_texts(data, beyond_ascii)
    if extra:
        yield from _binary_texts(extra, beyond_ascii)


def _binary_texts(data: bytes, beyond_ascii: bool) -> Iterator[Text]:
    for start in range(0, len(data), WINDOW):
        window: bytes = data[max(0, start - OVERLAP) : start + WINDOW]
        wide: str = "\n".join(match.group(0).replace(b"\0", b"").decode("latin-1") for match in WIDE_RUN.finditer(window))
        raw: str = window.decode("latin-1")
        for text in (raw, wide, window.decode("utf-8", "replace") if beyond_ascii else ""):
            if text:
                yield Text("raw", text)
                yield Text("readable", "\n".join(READABLE_RUN.findall(text)))


def png_text(data: bytes) -> bytes:
    """The compressed text chunks of a PNG, unpacked. Tools leave paths and names in them."""
    found: list[bytes] = []
    position: int = len(PNG)
    while position + 8 <= len(data):
        size: int = int.from_bytes(data[position : position + 4], "big")
        kind: bytes = data[position + 4 : position + 8]
        body: bytes = data[position + 8 : position + 8 + size]
        position += 12 + size
        if kind not in (b"zTXt", b"iTXt", b"iCCP"):
            continue
        # The compressed text starts after the keyword and, in iTXt, after four more fields.
        for start in (match.end() for match in itertools.islice(re.finditer(rb"\0", body), 5)):
            for skip in (0, 1):
                try:
                    found.append(zlib.decompressobj().decompress(body[start + skip :], WINDOW))
                except zlib.error:
                    continue
    return b"\n\0".join(found)


# Archives

UNREADABLE: Final[tuple[type[Exception], ...]] = (
    zipfile.BadZipFile,
    tarfile.TarError,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    OSError,
    RuntimeError,  # zipfile's answer to a password-protected member
    NotImplementedError,
    ValueError,
)

OPENERS: Final[tuple[tuple[bytes, Callable[[IO[bytes]], IO[bytes]]], ...]] = (
    (b"\x1f\x8b", lambda stream: io.BufferedReader(gzip.GzipFile(fileobj=stream))),
    (b"BZh91AY&SY", lambda stream: bz2.BZ2File(stream)),
    (b"\xfd7zXZ\x00", lambda stream: lzma.LZMAFile(stream)),
)


class TooLarge(Exception):
    """A packed file grows past MAX_UNPACKED_BYTES."""


def _read_all(stream: IO[bytes]) -> bytes:
    data: bytes = stream.read(MAX_UNPACKED_BYTES + 1)
    if len(data) > MAX_UNPACKED_BYTES:
        raise TooLarge
    return data


def is_archive(data: bytes) -> bool:
    """Whether `contents` will open this file rather than search its bytes."""
    return _is_zip(data) or _is_tar(data) or any(data.startswith(magic) for magic, _ in OPENERS)


def _is_zip(data: bytes) -> bool:
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return True
    # A zip may follow other bytes, as in an installer that unpacks itself. A tar whose last file is a zip looks the same.
    return not _is_tar(data) and b"\0" in data and zipfile.is_zipfile(io.BytesIO(data))


def _is_tar(data: bytes) -> bool:
    return data[257:262] == b"ustar"


def contents(label: str, path: str, data: bytes, depth: int = 0) -> Iterator[Content]:
    """The file itself, or, for an archive, every file in it, as deep as they go."""
    for magic, name in CLOSED_FORMATS:
        if data.startswith(magic):
            yield Unread(label, path, f"{name}, which this scan cannot open")
            return
    if data and BROTLI_NAME.search(path):
        yield Unread(label, path, "a Brotli file, which this scan cannot open")
        return
    if not is_archive(data):
        yield Piece(label, path, data)
        return
    if depth >= MAX_DEPTH:
        yield Unread(label, path, f"an archive more than {MAX_DEPTH} deep")
        return
    try:
        if _is_zip(data):
            yield from _zip_contents(label, path, data, depth)
        elif _is_tar(data):
            yield from _tar_contents(label, path, data, depth)
        else:
            opener: Callable[[IO[bytes]], IO[bytes]] = next(opener for magic, opener in OPENERS if data.startswith(magic))
            # gzip keeps the name of the file it packed, uncompressed, at the start.
            yield Piece(f"{label} (header)", path, data[:512], "note")
            with opener(io.BytesIO(data)) as stream:
                unpacked: bytes = _read_all(stream)
            yield from contents(label, re.sub(r"\.(?:gz|bz2|xz)$", "", path), unpacked, depth + 1)
    except TooLarge:
        yield Unread(label, path, "it unpacks to more than 1 GB")
    except UNREADABLE as error:
        yield Unread(label, path, f"it cannot be unpacked ({type(error).__name__})")


def _zip_contents(label: str, path: str, data: bytes, depth: int) -> Iterator[Content]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members: list[zipfile.ZipInfo] = archive.infolist()
        first: int = min((member.header_offset for member in members), default=0)
        notes: bytes = b"\n".join([archive.comment, *(member.comment for member in members)])
        if first:
            yield Piece(f"{label} (before the archive)", path, data[:first], "note")
        if notes.strip():
            yield Piece(f"{label} (comments)", path, notes, "note")
        for member in members:
            if member.is_dir():
                yield Piece(f"{label}!{member.filename}", member.filename, b"", "folder")
                continue
            with archive.open(member) as stream:
                unpacked: bytes = _read_all(stream)
            yield from contents(f"{label}!{member.filename}", member.filename, unpacked, depth + 1)


def _tar_contents(label: str, path: str, data: bytes, depth: int) -> Iterator[Content]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        owners: set[str] = set()
        for member in archive:
            owners.update((member.uname, member.gname))
            name: str = f"{label}!{member.name}"
            stream: IO[bytes] | None = archive.extractfile(member) if member.isfile() else None
            if stream is None:
                yield Piece(name, member.name, member.linkname.encode("utf-8", "replace"), "folder" if member.isdir() else "file")
            else:
                yield from contents(name, member.name, _read_all(stream), depth + 1)
        # A tar records who packed it on every entry.
        if any(owners):
            yield Piece(f"{label} (owner names)", path, "\n".join(sorted(owners)).encode("utf-8", "replace"), "note")
