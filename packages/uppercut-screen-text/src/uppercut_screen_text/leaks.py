"""Find every stretch of a video where private text is readable, and the cover window that hides each one."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .patterns import Compiled, matches
from .reader import Reader
from .video import Video, frames, probe

Window = Tuple[float, float]


@dataclass
class Leak:
    first: float  # seconds the text is first readable
    end: float  # seconds it is gone
    frames: int
    pattern: str
    texts: List[str]
    box: List[int]  # x0, y0, x1, y1 around every match
    cover: List[float]  # the window that hides it: the leak plus the pad
    inside_cover: Optional[List[float]] = None  # the declared cover that left it visible


@dataclass
class LeakReport:
    video: str
    frames: int  # frames the file holds
    frames_decoded: int
    frames_read: int
    ocr_runs: int
    windows: List[List[float]]
    leaks: List[Leak] = field(default_factory=list)
    covers: List[List[float]] = field(default_factory=list)

    @property
    def short(self) -> bool:
        return self.frames_decoded < self.frames

    @property
    def ok(self) -> bool:
        return not self.leaks and not self.short

    def as_dict(self) -> dict:
        return asdict(self)


def merge(spans) -> List[List[float]]:
    out: List[List[float]] = []
    for a, b in sorted([list(s) for s in spans]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def changed(frame: np.ndarray, previous: np.ndarray) -> bool:
    """True when some 1/16 by 1/16 cell of the picture moved by more than 3 grey levels on average."""
    d = (np.maximum(frame, previous) - np.minimum(frame, previous))[::2, ::2]
    h, w = d.shape[0] // 16 * 16, d.shape[1] // 16 * 16
    if not h or not w:
        return bool(d.mean() > 3)
    return float(d[:h, :w].reshape(16, h // 16, 16, w // 16).mean((1, 3)).max()) > 3


def _scan(path, video: Video, patterns, windows, edge, step, reader, ffmpeg):
    """({frame index: matches}, frames decoded, frames read)."""
    times = video.times
    ends = [t for window in windows for t in window]
    # the unread frames since the last read one, so a hit can be walked back to its first frame
    backlog: deque = deque(maxlen=max(1, round(step / video.frame_length)) + 1)
    hits: dict = {}
    count, reads, tick, last_change = 0, 0, -1, -99
    previous, was_changing, in_hit = None, False, False
    for i, frame in enumerate(frames(path, video.width, video.height, ffmpeg)):
        t = times[min(i, len(times) - 1)]
        count = i + 1
        changing = previous is not None and changed(frame, previous)
        onset = changing and not was_changing and i - last_change >= 6
        previous, was_changing = frame, changing
        if onset:
            last_change = i
        new_tick = int(t / step + 1e-6) != tick
        tick = int(t / step + 1e-6)
        if not (in_hit or onset or new_tick or i == len(times) - 1 or any(abs(t - e) <= edge for e in ends)):
            backlog.append((i, frame))
            continue
        found = matches(reader(frame), patterns)
        reads += 1
        if found:
            hits[i] = found
            if not in_hit:
                for j, older in reversed(backlog):
                    earlier = matches(reader(older), patterns)
                    reads += 1
                    if not earlier:
                        break
                    hits[j] = earlier
        in_hit = bool(found)
        backlog.clear()
    for i, frame in backlog:  # left only when the file ended short of its last frame
        found = matches(reader(frame), patterns)
        reads += 1
        if found:
            hits[i] = found
    return hits, count, reads


def _group(hits: dict, video: Video, pad: float, windows) -> List[Leak]:
    out: List[Leak] = []
    run: List[int] = []
    for i in [*sorted(hits), None]:
        if run and (i is None or i != run[-1] + 1):
            found = [m for j in run for m in hits[j]]
            first = video.times[min(run[0], len(video.times) - 1)]
            end = video.times[min(run[-1], len(video.times) - 1)] + video.frame_length
            boxes = [m["box"] for m in found]
            inside = next((list(w) for w in windows if w[0] <= first < w[1]), None)
            out.append(Leak(
                first=round(first, 3), end=round(end, 3), frames=len(run),
                pattern=", ".join(sorted({m["pattern"] for m in found})),
                texts=sorted({m["text"] for m in found}),
                box=[min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                     max(b[3] for b in boxes)],
                cover=[round(max(0.0, first - pad), 3), round(min(video.duration, end + pad), 3)],
                inside_cover=inside))
            run = []
        if i is not None:
            run.append(i)
    return out


def check(path, patterns: Sequence[Compiled], windows: Sequence[Window] = (), *, pad: float = 0.5, edge: float = 0.6,
          step: float = 0.25, reader: Optional[Reader] = None, ffmpeg: str = "ffmpeg",
          ffprobe: str = "ffprobe") -> LeakReport:
    """Read the video and report every stretch where a pattern is readable.

    Read: every frame within `edge` seconds of each end of a covered window, one frame every `step` seconds
    elsewhere, the first and last frame, and the frame where a still picture suddenly changes. Once a frame hits,
    every frame back to the previous read and on to the next clean one is read, so a leak has its exact first and
    last frame. Raises ValueError when the file has no video or does not decode.
    """
    if step <= 0 or pad < 0 or edge < 0:
        raise ValueError("step must be above 0, pad and edge 0 or more")
    video = probe(path, ffprobe)
    reader = reader or Reader()
    hits, count, reads = _scan(path, video, patterns, windows, edge, step, reader, ffmpeg)
    leaks = _group(hits, video, pad, windows)
    return LeakReport(video=str(path), frames=len(video.times), frames_decoded=count, frames_read=reads,
                      ocr_runs=reader.runs, windows=[list(w) for w in windows], leaks=leaks,
                      covers=merge(leak.cover for leak in leaks))


def cover_command(path, covers, out=None, ffmpeg: str = "ffmpeg") -> List[str]:
    """The ffmpeg command that paints the whole picture black during each cover window."""
    path = Path(path)
    out = out or path.with_name(f"{path.stem}.covered.mp4")
    enable = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in covers)
    return [ffmpeg, "-nostdin", "-y", "-i", str(path), "-vf",
            f"drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='{enable}'", "-c:v", "libx264", "-crf", "16",
            "-pix_fmt", "yuv420p", "-c:a", "copy", str(out)]
