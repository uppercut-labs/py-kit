"""Cuts the top off a screenshot, where the owner's notifications and the clock are.

Works on the 8-bit PNG files that Android's `screencap` writes, with the standard library alone.
"""

from __future__ import annotations

import struct
import zlib
from typing import Final

from uppercut_android_device.errors import PhoneError

SIGNATURE: Final[bytes] = b"\x89PNG\r\n\x1a\n"
END_CHUNK: Final[bytes] = b"\x00\x00\x00\x00IEND\xaeB`\x82"
# Bytes in a pixel, by PNG colour type: grey, colour, grey with alpha, colour with alpha.
CHANNELS: Final[dict[int, int]] = {0: 1, 2: 3, 4: 2, 6: 4}


def is_whole_png(data: bytes) -> bool:
    return data.startswith(SIGNATURE) and data.endswith(END_CHUNK)


def crop_top(data: bytes, rows: int) -> bytes:
    """The same picture without its first `rows` rows of pixels."""
    if rows == 0:
        return data
    header: bytes = data[16:29]
    width: int
    height: int
    depth: int
    colour: int
    width, height, depth, colour, _packing, _filters, interlaced = struct.unpack(">IIBBBBB", header)
    if depth != 8 or colour not in CHANNELS or interlaced:
        raise PhoneError("the screenshot is in a form of PNG that this package cannot crop")
    if not 0 <= rows < height:
        raise PhoneError(f"{rows} rows cannot be cut from a picture of {height}")
    pixel: int = CHANNELS[colour]
    row_size: int = 1 + width * pixel
    chunks: list[tuple[bytes, bytes]] = _chunks(data)
    packed: bytes = b"".join(content for kind, content in chunks if kind == b"IDAT")
    pixels: bytes = zlib.decompress(packed)
    if len(pixels) != row_size * height:
        raise PhoneError("the screenshot is damaged")
    # A row is stored as its difference from the row above, so only the rows down to the new first
    # one have to be worked out. The ones after it stay as they are.
    row: bytes = bytes(row_size - 1)
    for index in range(rows + 1):
        start: int = index * row_size
        row = _unfiltered(pixels[start], pixels[start + 1 : start + row_size], row, pixel)
    kept: bytes = b"\x00" + row + pixels[(rows + 1) * row_size :]
    output: bytes = SIGNATURE + _chunk(
        b"IHDR", struct.pack(">II", width, height - rows) + header[8:]
    )
    for kind, content in chunks:
        # What describes the colours stays. A text or a time does not.
        if kind in (b"sRGB", b"gAMA", b"cHRM", b"iCCP"):
            output += _chunk(kind, content)
    return output + _chunk(b"IDAT", zlib.compress(kept, 6)) + END_CHUNK


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    found: list[tuple[bytes, bytes]] = []
    position: int = len(SIGNATURE)
    while position < len(data):
        size: int = struct.unpack_from(">I", data, position)[0]
        found.append((data[position + 4 : position + 8], data[position + 8 : position + 8 + size]))
        position += size + 12
    return found


def _chunk(kind: bytes, content: bytes) -> bytes:
    checked: bytes = kind + content
    return struct.pack(">I", len(content)) + checked + struct.pack(">I", zlib.crc32(checked))


def _unfiltered(kind: int, stored: bytes, above: bytes, pixel: int) -> bytes:
    """One row's real bytes (PNG specification, 9.2)."""
    row: bytearray = bytearray(stored)
    for index, value in enumerate(stored):
        left: int = row[index - pixel] if index >= pixel else 0
        up: int = above[index]
        corner: int = above[index - pixel] if index >= pixel else 0
        guess: int = 0
        if kind == 1:
            guess = left
        elif kind == 2:
            guess = up
        elif kind == 3:
            guess = (left + up) // 2
        elif kind == 4:
            guess = _paeth(left, up, corner)
        row[index] = (value + guess) & 0xFF
    return bytes(row)


def _paeth(left: int, up: int, corner: int) -> int:
    estimate: int = left + up - corner
    distances: tuple[int, int, int] = (
        abs(estimate - left),
        abs(estimate - up),
        abs(estimate - corner),
    )
    if distances[0] <= distances[1] and distances[0] <= distances[2]:
        return left
    return up if distances[1] <= distances[2] else corner
