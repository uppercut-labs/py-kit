"""What a media file says about itself, read with ffprobe. Nothing is decoded here."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO, Final, TypeAlias

ERROR_TAIL_CHARACTERS: Final[int] = 600
QUARTER_TURNS: Final[frozenset[int]] = frozenset({90, 270})

Table: TypeAlias = Mapping[str, object]


class MediaError(Exception):
    """The file could not be read or measured at all; the message says why."""


@dataclass(frozen=True)
class Color:
    """The color tags of a picture. None means the file does not say."""

    primaries: str | None
    transfer: str | None
    matrix: str | None


@dataclass(frozen=True)
class Video:
    """The picture stream. Cover art in an audio file is not one."""

    index: int
    codec: str
    width: int
    height: int
    rotation: int
    pixel_format: str | None
    frame_rate: Fraction | None
    color: Color


@dataclass(frozen=True)
class Audio:
    """The first sound stream."""

    index: int
    codec: str
    sample_rate: int
    channels: int


@dataclass(frozen=True)
class Media:
    """A file's facts. `width` and `height` are as the picture is shown, after any rotation."""

    path: Path
    size_bytes: int
    container: str
    duration_seconds: float | None
    video: Video | None
    audio: Audio | None
    audio_streams: int
    is_faststart: bool | None


def find_tool(name: str) -> str:
    """The full path of ffmpeg or ffprobe."""
    found: str | None = shutil.which(name)
    if found is None:
        raise MediaError(f"{name} was not found on PATH")
    return found


def probe(path: str | Path) -> Media:
    """Read a file's facts. Raises MediaError when it is missing, unreadable, or holds neither picture nor sound."""
    file: Path = Path(path)
    if not file.is_file():
        raise MediaError(f"{file} is not a file")
    # The file: prefix keeps a name such as "take 1:2.mp4" or "-out.mp4" from being read as an address or an option.
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [find_tool("ffprobe"), "-v", "error", "-of", "json", "-show_format", "-show_streams", f"file:{file}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if done.returncode != 0:
        raise MediaError(f"ffprobe could not read {file}: {done.stderr.strip()[-ERROR_TAIL_CHARACTERS:]}")
    data: Table = _table(json.loads(done.stdout))
    streams: list[Table] = [_table(stream) for stream in _items(data.get("streams"))]
    pictures: list[Table] = [stream for stream in streams if stream.get("codec_type") == "video" and not _is_cover_art(stream)]
    sounds: list[Table] = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if not pictures and not sounds:
        raise MediaError(f"{file} has no picture and no sound")
    container: Table = _table(data.get("format"))
    name: str = _text(container.get("format_name")) or "unknown"
    return Media(
        path=file,
        size_bytes=file.stat().st_size,
        container=name,
        duration_seconds=_seconds(container.get("duration")),
        video=_video(pictures[0]) if pictures else None,
        audio=_audio(sounds[0]) if sounds else None,
        audio_streams=len(sounds),
        is_faststart=_is_faststart(file) if "mp4" in name.split(",") else None,
    )


def _video(stream: Table) -> Video:
    rotation: int = _rotation(stream)
    width: int = _whole(stream.get("width"))
    height: int = _whole(stream.get("height"))
    if rotation in QUARTER_TURNS:
        width, height = height, width
    return Video(
        index=_whole(stream.get("index")),
        codec=_text(stream.get("codec_name")) or "unknown",
        width=width,
        height=height,
        rotation=rotation,
        pixel_format=_text(stream.get("pix_fmt")),
        frame_rate=_rate(stream.get("avg_frame_rate")) or _rate(stream.get("r_frame_rate")),
        color=Color(
            primaries=_tag(stream.get("color_primaries")),
            transfer=_tag(stream.get("color_transfer")),
            matrix=_tag(stream.get("color_space")),
        ),
    )


def _audio(stream: Table) -> Audio:
    return Audio(
        index=_whole(stream.get("index")),
        codec=_text(stream.get("codec_name")) or "unknown",
        sample_rate=_whole(stream.get("sample_rate")),
        channels=_whole(stream.get("channels")),
    )


def _is_cover_art(stream: Table) -> bool:
    return _table(stream.get("disposition")).get("attached_pic") == 1


def _rotation(stream: Table) -> int:
    """Degrees, 0 to 359. Newer ffprobe versions give it as side data, older ones as a tag."""
    for item in _items(stream.get("side_data_list")):
        side: Table = _table(item)
        if "rotation" in side:
            return round(float(str(side["rotation"]))) % 360
    return round(float(_text(_table(stream.get("tags")).get("rotate")) or 0)) % 360


def _is_faststart(file: Path) -> bool:
    """Whether an MP4 or MOV has its index (moov) before its data (mdat), so that it can play while it downloads."""
    end: int = file.stat().st_size
    with file.open("rb") as handle:
        at: int = 0
        while at + 8 <= end:
            kind, length = _box(handle, at, end)
            if kind in (b"moov", b"mdat"):
                return kind == b"moov"
            if length < 8:
                break
            at += length
    return False


def _box(handle: BinaryIO, at: int, end: int) -> tuple[bytes, int]:
    handle.seek(at)
    head: bytes = handle.read(16)
    length: int = int.from_bytes(head[:4], "big")
    if length == 1:
        length = int.from_bytes(head[8:16], "big")
    elif length == 0:
        length = end - at
    return head[4:8], length


def _table(value: object) -> Table:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise MediaError("ffprobe gave an answer this program does not know")
    return {str(key): item for key, item in value.items()}


def _items(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _tag(value: object) -> str | None:
    text: str | None = _text(value)
    return None if text in ("unknown", "reserved", "unspecified") else text


def _whole(value: object) -> int:
    if isinstance(value, int):
        return value
    text: str | None = _text(value)
    return int(text) if text is not None and text.isdigit() else 0


def _seconds(value: object) -> float | None:
    text: str | None = _text(value)
    try:
        return None if text is None else float(text)
    except ValueError:
        return None


def _rate(value: object) -> Fraction | None:
    text: str | None = _text(value)
    try:
        rate: Fraction = Fraction(text or "0")
    except (ValueError, ZeroDivisionError):
        return None
    return rate if rate > 0 else None
