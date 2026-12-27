"""Make a Mac icon file from one PNG image, with Apple's own tools."""

from __future__ import annotations

import struct
import tempfile
from pathlib import Path
from typing import Final

from .errors import BundleError
from .tools import pack_iconset, resize_png

# The sizes in points that a Mac icon has, each at normal and double scale, and so the pixels that sips has to make.
_POINTS: Final[tuple[int, ...]] = (16, 32, 128, 256, 512)
_LARGEST: Final[int] = 1024
_PNG: Final[bytes] = b"\x89PNG\r\n\x1a\n"


def png_size(image: bytes) -> tuple[int, int]:
    """Width and height in pixels."""
    if not image.startswith(_PNG) or image[12:16] != b"IHDR" or len(image) < 24:
        raise BundleError("the icon is not a PNG image")
    width, height = struct.unpack(">II", image[16:24])
    return width, height


def make_icon(source: Path, destination: Path) -> None:
    """Copy an .icns file, or make one from a square PNG of at least 1024 pixels. Nothing is cropped or enlarged."""
    image: bytes = source.read_bytes()
    if image.startswith(b"icns"):
        if len(image) != struct.unpack(">I", image[4:8])[0]:
            raise BundleError(f"{source} is a damaged icon file")
        destination.write_bytes(image)
        return
    try:
        width, height = png_size(image)
    except BundleError as error:
        raise BundleError(f"{source} is neither a PNG image nor an .icns file") from error
    if width != height or width < _LARGEST:
        raise BundleError(f"{source} is {width} by {height}. An icon needs a square PNG of at least 1024 pixels")
    # iconutil writes the small sizes in a form of their own. As PNG they come out scrambled inside an app, and so do the
    # larger ones that macOS scales down when the small ones are missing.
    with tempfile.TemporaryDirectory(prefix="mac-app-bundle-") as work:
        folder: Path = Path(work) / "icon.iconset"
        folder.mkdir()
        for points in _POINTS:
            resize_png(source, points, folder / f"icon_{points}x{points}.png")
            resize_png(source, points * 2, folder / f"icon_{points}x{points}@2x.png")
        pack_iconset(folder, destination)
