"""Whether an app has the icon its Info.plist promises."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from .bundle import Item

LARGE_ICNS: Final[frozenset[bytes]] = frozenset({b"ic09", b"ic10", b"ic14"})  # 512 pixels and up.
CATALOG_START: Final[bytes] = b"BOMStore"


def icon_problem(item: Item) -> str | None:
    """What is wrong with the icon, or None."""
    info: Mapping[str, object] = item.info or {}
    contents: Path = item.folder / "Contents"
    resources: Path = contents / "Resources" if contents.is_dir() else item.folder
    named: str | None = _text(info, "CFBundleIconFile")
    if named is not None:
        return _icns_problem(resources / (named if Path(named).suffix else f"{named}.icns"))
    primary: Mapping[str, object] = _mapping(_mapping(info, "CFBundleIcons"), "CFBundlePrimaryIcon")
    in_catalog: str | None = _text(info, "CFBundleIconName") or _text(primary, "CFBundleIconName")
    if in_catalog is not None:
        return _catalog_problem(resources / "Assets.car", in_catalog)
    files: object = primary.get("CFBundleIconFiles")
    if not isinstance(files, list) or not files:
        return "Info.plist names no icon"
    missing: list[str] = [str(name) for name in files if not list(resources.glob(f"{Path(str(name)).stem}*.png"))]
    return f"the icon files {', '.join(missing)} are not in the app" if missing else None


def _catalog_problem(catalog: Path, name: str) -> str | None:
    if not catalog.is_file():
        return f'the icon "{name}" is in no asset catalog: there is no Assets.car'
    with catalog.open("rb") as stream:
        return None if stream.read(len(CATALOG_START)) == CATALOG_START else "Assets.car is broken"


def _icns_problem(file: Path) -> str | None:
    if not file.is_file():
        return f"the icon {file.name} is not in the app"
    data: bytes = file.read_bytes()
    if len(data) < 8 or data[:4] != b"icns" or struct.unpack_from(">I", data, 4)[0] != len(data):
        return f"{file.name} is not a whole icon file"
    kinds: set[bytes] = set()
    position: int = 8
    while position + 8 <= len(data):
        size: int = struct.unpack_from(">I", data, position + 4)[0]
        if size < 8 or position + size > len(data):
            return f"{file.name} is not a whole icon file"
        kinds.add(data[position : position + 4])
        position += size
    return None if kinds & LARGE_ICNS else f"{file.name} has no picture of 512 pixels or more"


def _text(source: Mapping[str, object], key: str) -> str | None:
    value: object = source.get(key)
    return value if isinstance(value, str) and value else None


def _mapping(source: Mapping[str, object], key: str) -> Mapping[str, object]:
    value: object = source.get(key)
    return value if isinstance(value, dict) else {}
