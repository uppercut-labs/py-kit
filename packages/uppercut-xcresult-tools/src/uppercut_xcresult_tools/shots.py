"""Copies the pictures a UI test attached out of a result bundle, under the names the test gave them."""

from __future__ import annotations

import re
import shutil
import tempfile
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .bundle import TOOL, InputError, as_list, as_object, is_bundle, read_json, run_tool, text_of

PICTURES: Final[frozenset[str]] = frozenset({".png", ".jpg", ".jpeg", ".heic"})
PNG_START: Final[bytes] = b"\x89PNG\r\n\x1a\n"
PNG_END: Final[bytes] = b"IEND\xaeB`\x82"
ADDED_BY_XCODE: Final[re.Pattern[str]] = re.compile(r"_\d+_[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$")


class ShotError(ValueError):
    """The screenshots are not a set to trust: none, two with one name, or a broken file."""


@dataclass(frozen=True)
class _Shot:
    name: str
    source: Path
    test: str


def export_shots(path: Path, out: Path, name: str | None = None, test: str | None = None) -> list[Path]:
    """Writes every matching picture to `out` as a PNG and gives the files back, sorted.

    `path` is a result bundle, or a folder that `xcresulttool export attachments` wrote. `name` is a regular expression for
    the whole name; with a group in it, the file gets the group's text. `test` keeps to one test. Nothing is written unless
    the whole set is good.
    """
    with tempfile.TemporaryDirectory(prefix="xcresult-shots-") as scratch:
        attachments: Path = path
        if is_bundle(path):
            attachments = Path(scratch) / "attachments"
            run_tool([*TOOL, "export", "attachments", "--path", str(path), "--output-path", str(attachments)])
        shots: list[_Shot] = _select(attachments, re.compile(name) if name is not None else None, test)
        ready: Path = Path(scratch) / "ready"
        ready.mkdir()
        for shot in shots:
            _write_png(shot, ready / f"{shot.name}.png")
        out.mkdir(parents=True, exist_ok=True)
        return sorted(Path(shutil.copyfile(file, out / file.name)) for file in ready.iterdir())


def _select(folder: Path, wanted: re.Pattern[str] | None, test: str | None) -> list[_Shot]:
    manifest: Path = folder / "manifest.json"
    if not manifest.is_file():
        raise InputError(f"{folder} is neither a result bundle nor a folder of exported attachments: it has no manifest.json")
    chosen: dict[str, _Shot] = {}
    for entry in as_list(read_json(manifest), str(manifest)):
        record: Mapping[str, object] = as_object(entry, "an entry of the manifest")
        identifier: str = text_of(record, "testIdentifier", "an entry of the manifest")
        if test is not None and test.removesuffix("()") != identifier.removesuffix("()"):
            continue
        for item in as_list(record.get("attachments", []), "attachments"):
            shot: _Shot | None = _shot(folder, as_object(item, "an attachment"), identifier, wanted)
            if shot is None:
                continue
            # The usual disk of a Mac takes Cart.png and cart.png for one file, and two ways to write an accent too.
            key: str = unicodedata.normalize("NFC", shot.name).casefold()
            if key in chosen:
                raise ShotError(f'two screenshots are named "{shot.name}": one in {chosen[key].test}, one in {identifier}')
            chosen[key] = shot
    if not chosen:
        raise ShotError("no screenshot matched" if wanted is not None or test is not None else "the tests attached no screenshot")
    return list(chosen.values())


def _shot(folder: Path, item: Mapping[str, object], test: str, wanted: re.Pattern[str] | None) -> _Shot | None:
    exported: str = text_of(item, "exportedFileName", "an attachment")
    if Path(exported).name != exported:
        raise InputError(f"the manifest names a file outside its folder: {exported}")
    suggested: object = item.get("suggestedHumanReadableName", exported)
    label: str = suggested if isinstance(suggested, str) else exported
    if Path(exported).suffix.lower() not in PICTURES:
        return None
    name: str = ADDED_BY_XCODE.sub("", _without_picture_ending(label))
    if wanted is not None:
        match: re.Match[str] | None = wanted.fullmatch(name)
        if match is None:
            return None
        name = match.group(1) if wanted.groups else name
    if not name or name.startswith(".") or "/" in name:
        raise ShotError(f'"{name}" in {test} is not a name for a file')
    return _Shot(name, folder / exported, test)


def _without_picture_ending(name: str) -> str:
    """Only a picture's ending goes, so "Home 2.0" keeps its dot."""
    return name[: -len(Path(name).suffix)] if Path(name).suffix.lower() in PICTURES else name


def _write_png(shot: _Shot, target: Path) -> None:
    if not shot.source.is_file():
        raise ShotError(f'the file of "{shot.name}" is missing: {shot.source.name}')
    if shot.source.suffix.lower() != ".png":
        run_tool(["sips", "-s", "format", "png", str(shot.source), "--out", str(target)])
    else:
        shutil.copyfile(shot.source, target)
    data: bytes = target.read_bytes() if target.is_file() else b""
    if not data.startswith(PNG_START) or not data.endswith(PNG_END):
        raise ShotError(f'"{shot.name}" is not a whole PNG file')
