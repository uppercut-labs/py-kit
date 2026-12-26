"""Two versions of one video, frame for frame."""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import numpy as np

from . import media
from ._fault import Fault, Ranges, within

COLUMNS = 64


class FrameChange(NamedTuple):
    block: float       # largest difference of one block, 0-1
    mean: float        # difference of the whole frame, 0-1
    old_luma: float
    new_luma: float
    jump: float        # how far the old frame is from the old frame before it


def grid_size(width: int, height: int) -> tuple[int, int]:
    return COLUMNS, max(2, round(COLUMNS * height / width))


def frame_changes(old: str, new: str, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> Iterator[FrameChange]:
    """One row per frame pair. The files are subtracted at full size inside ffmpeg and averaged into 64 blocks across, so a
    small local change stands out from the noise of a second encode."""
    info = media.probe(old, ffprobe=ffprobe)
    w, h = grid_size(info.width, info.height)
    graph = (f"[0:v]format=yuv444p,setpts=N/TB,split[o1][o2];"
             f"[1:v]scale={info.width}:{info.height},format=yuv444p,setpts=N/TB,split[n1][n2];"
             f"[o1][n1]blend=all_mode=difference:shortest=1,scale={w}:{h}:flags=area[d];"
             f"[o2]scale={w}:{h}:flags=area[o];[n2]scale={w}:{h}:flags=area[n];[d][o][n]vstack=inputs=3:shortest=1[v]")
    args = ["-i", str(old), "-i", str(new), "-filter_complex", graph, "-map", "[v]", "-pix_fmt", "yuv444p"]
    last = None
    for planes in media.raw_frames(args, (3, 3, h, w), ffmpeg=ffmpeg):
        f = planes.astype(np.float32) / 255
        difference, a, b = f[:, 0], f[0, 1], f[0, 2]
        yield FrameChange(float(difference.max()), float(difference.mean(axis=(1, 2)).max()), float(a.mean()), float(b.mean()),
                          float(np.abs(a - last).mean()) if last is not None else 0.0)
        last = a


def shot_starts(changes: list[FrameChange]) -> list[int]:
    """Frames that start a shot of the old version."""
    jump = np.array([c.jump for c in changes])
    found = [0]
    for i in range(1, len(jump)):
        if jump[i] > 0.02 and jump[i] > 5 * (np.median(jump[max(1, i - 8):i + 9]) + 1e-4) and i - found[-1] > 1:
            found.append(i)
    return found


def changed_frames(changes: list[FrameChange], *, block: float = 12 / 255, mean: float = 4 / 255) -> np.ndarray:
    return np.array([c.block > block or c.mean > mean for c in changes], bool)


def changes_outside(changes: list[FrameChange], fps: float, allowed: Ranges = ()) -> list[Fault]:
    """Every shot that changed outside the allowed ranges, with its luma in both versions."""
    allowed, faults = list(allowed), []
    stray = changed_frames(changes) & ~np.array([within(i / fps, i / fps, allowed, 0.5 / fps) for i in range(len(changes))], bool)
    edges = [*shot_starts(changes), len(changes)]
    for number, (a, b) in enumerate(zip(edges, edges[1:]), 1):
        hit = np.flatnonzero(stray[a:b]) + a
        if len(hit):
            rows = [changes[i] for i in hit]
            faults.append(Fault(round(hit[0] / fps, 3), (
                f"shot {number} ({a / fps:.2f}-{b / fps:.2f}s): {len(hit)} frames differ between {hit[0] / fps:.2f} and "
                f"{(hit[-1] + 1) / fps:.2f}s, up to {max(r.block for r in rows) * 255:.0f}/255 in a block, luma "
                f"{np.mean([r.old_luma for r in rows]):.2f} -> {np.mean([r.new_luma for r in rows]):.2f}")))
    return faults


def picture_gap(a: np.ndarray, b: np.ndarray, *, apart: float = 0.08) -> float:
    """Share of two small luma pictures (0-1) that differs once their overall level is matched: a still against the frame it
    previews, whatever the colour range each was saved in."""
    return float((np.abs((a - a.mean()) - (b - b.mean())) > apart).mean())
