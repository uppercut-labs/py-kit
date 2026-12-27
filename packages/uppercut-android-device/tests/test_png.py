"""Cropping, held against Pillow's own reader and writer."""

from __future__ import annotations

import io
import random
import struct
import zlib
from typing import Final

import pytest
from PIL import Image
from uppercut_android_device import PhoneError
from uppercut_android_device.png import crop_top, is_whole_png

WIDTH: Final[int] = 37
HEIGHT: Final[int] = 29


def filtered(pixels: bytes, channels: int, colour: int) -> bytes:
    """A PNG in which the rows use each of the five filters in turn."""
    size: int = WIDTH * channels
    rows: bytes = b""
    above: bytes = bytes(size)
    for index in range(HEIGHT):
        row: bytes = pixels[index * size : (index + 1) * size]
        kind: int = index % 5
        stored: bytearray = bytearray()
        for at, value in enumerate(row):
            left: int = row[at - channels] if at >= channels else 0
            corner: int = above[at - channels] if at >= channels else 0
            up: int = above[at]
            nearest: int = min((left, up, corner), key=lambda one: abs(left + up - corner - one))
            guess: int = (0, left, up, (left + up) // 2, nearest)[kind]
            stored.append((value - guess) & 0xFF)
        rows += bytes([kind]) + bytes(stored)
        above = row
    parts: list[tuple[bytes, bytes]] = [
        (b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, colour, 0, 0, 0)),
        (b"tEXt", b"where\x00a private note"),
        (b"IDAT", zlib.compress(rows)[:200]),
        (b"IDAT", zlib.compress(rows)[200:]),
        (b"IEND", b""),
    ]
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        for kind, data in parts
    )


@pytest.mark.parametrize(
    ("channels", "colour", "mode"), [(4, 6, "RGBA"), (3, 2, "RGB"), (1, 0, "L")]
)
@pytest.mark.parametrize("rows", [1, 2, 3, 4, 5, 28])
def test_the_rest_of_the_picture_is_the_same(
    channels: int, colour: int, mode: str, rows: int
) -> None:
    pixels: bytes = random.Random(7).randbytes(WIDTH * HEIGHT * channels)
    data: bytes = filtered(pixels, channels, colour)
    whole: Image.Image = Image.open(io.BytesIO(data))
    assert (whole.mode, whole.tobytes()) == (mode, pixels)
    cropped: bytes = crop_top(data, rows)
    assert is_whole_png(cropped)
    assert b"private" not in cropped
    picture: Image.Image = Image.open(io.BytesIO(cropped))
    assert picture.size == (WIDTH, HEIGHT - rows)
    assert picture.tobytes() == whole.crop((0, rows, WIDTH, HEIGHT)).tobytes()


def test_a_picture_pillow_wrote() -> None:
    saved: io.BytesIO = io.BytesIO()
    picture: Image.Image = Image.radial_gradient("L").convert("RGBA")
    picture.save(saved, format="PNG")
    cropped: Image.Image = Image.open(io.BytesIO(crop_top(saved.getvalue(), 100)))
    assert cropped.tobytes() == picture.crop((0, 100, 256, 256)).tobytes()


def test_what_it_cannot_crop() -> None:
    saved: io.BytesIO = io.BytesIO()
    Image.new("P", (4, 4)).save(saved, format="PNG")
    with pytest.raises(PhoneError, match="cannot crop"):
        crop_top(saved.getvalue(), 1)
    good: bytes = filtered(bytes(WIDTH * HEIGHT), 1, 0)
    for rows in (-1, HEIGHT):
        with pytest.raises(PhoneError, match="cannot be cut"):
            crop_top(good, rows)
    assert crop_top(good, 0) == good
    assert not is_whole_png(good[:-1])
