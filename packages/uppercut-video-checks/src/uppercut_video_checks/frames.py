"""Picture faults that show between frames, measured on one pass over a small copy of every frame."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence

import numpy as np

from . import media
from ._fault import Fault, Ranges, near, within
from ._grid import cell_means, detail, likeness
from .pops import SPAN, find_pop

WIDTH = 192


def content_zone(height: int, width: int) -> np.ndarray:
    """Mask of the frame without its border and without the band captions sit in."""
    zone = np.ones((height, width), bool)
    low, high = (0.72, 1.0) if width >= height else (0.56, 0.86)
    zone[int(low * height):int(high * height)] = False
    zone[:2], zone[-2:], zone[:, :2], zone[:, -2:] = False, False, False, False
    return zone


class FrameSeries:
    """What changes from frame to frame, from one pass with three frames in memory.

    `frames` yields float32 planes (3, height, width) or luma (height, width), 0-1, with sides that are multiples of 4.
    Around 192 px wide is what the thresholds below were measured at."""

    def __init__(self, frames: Iterable[np.ndarray], fps: float, *, still: float = 0.004, grid: int = 4):
        self.fps, self.still = fps, still
        half, quarter = max(1, round(fps / 2)), max(1, round(fps / 4))
        difference, luma, edges, content, layouts = [], [], [], [], []
        step, colour, same, scene, around, cell_change, drift = [], [], [], [], [], [], []
        window, self.pops = deque(maxlen=2 * SPAN + 1), []
        before = earlier = half_sum = quarter_sum = last_quarter = zone = None
        n = 0
        for frame in frames:
            planes = frame if frame.ndim == 3 else frame[None]
            y = planes[0]
            h, w = y.shape
            if zone is None:
                zone = content_zone(h, w)
            coarse = y.reshape(h // 4, 4, w // 4, 4).mean(axis=(1, 3))
            sharp = detail(y)
            now = (y, coarse, sharp, cell_means(sharp, 10))
            colour.append(np.stack([cell_means(p, 6) for p in planes]))
            if before is None:
                difference.append(0.0)
                cell_change.append(np.ones((grid, grid)))
                step.append(np.zeros((16, 16)))
                same.append(1.0)
                scene.append(1.0)
            else:
                change = np.abs(y - before[0])
                difference.append(float(change.mean()))
                cell_change.append(cell_means(change, grid))
                step.append(cell_means(np.abs(coarse - before[1]), 16))
                same.append(likeness(sharp, before[2]))
                scene.append(likeness(now[3], before[3]))   # where the detail sits: survives a move, not a cut
                around.append(likeness(now[3], earlier[3]) if earlier else 0.0)
            window.append(y)
            if n >= SPAN:   # the frame SPAN back has its frames on both sides now
                self.pops.append(find_pop(window, len(window) - 1 - SPAN))
            luma.append(float(y.mean()))
            edges.append(float((sharp > 0.08).mean()))
            half_sum = y.copy() if half_sum is None else half_sum + y
            quarter_sum = coarse if quarter_sum is None else quarter_sum + coarse
            n += 1
            if n % quarter == 0:
                if last_quarter is not None:
                    drift.append(cell_means(np.abs(quarter_sum - last_quarter) / quarter, grid) > 0.7 * still)
                last_quarter, quarter_sum = quarter_sum, None
            if n % half == 0:
                average = detail(half_sum / half)
                content.append(float((average[zone] > 0.03).mean()))
                layouts.append(cell_means((average > 0.03).astype(np.float32), 8))
                half_sum = None
            earlier, before = before, now
        if n == 0:
            raise ValueError("no frames")
        for k in range(min(SPAN, n), 0, -1):
            self.pops.append(find_pop(window, len(window) - k))
        if n % half and content:   # a tail under half a second takes the last whole half second's reading
            content.append(content[-1])
            layouts.append(layouts[-1])
        self.count, self.half = n, half / fps
        self.duration = n / fps
        self.difference, self.luma, self.edges = np.array(difference), np.array(luma), np.array(edges)
        self.content, self.layouts = content, layouts
        self.step, self.colour = np.array(step), np.array(colour)
        self.same, self.scene = np.array(same), np.array(scene)
        self.around = np.array([*around, 0.0])   # the same between the frames either side of each frame
        self.peak = np.sort(self.step.reshape(n, -1), axis=1)[:, -32:].mean(axis=1)   # the busiest eighth of the cells
        self.active = self._active(np.array(cell_change), drift, quarter)

    def _active(self, change: np.ndarray, drift: list[np.ndarray], quarter: int) -> np.ndarray:
        """Share of grid cells that move. A cell moves when it changed since the last frame and its quarter-second average
        changed too: film grain over a still picture changes every frame and averages out."""
        moving = change > self.still
        if drift:
            for i in range(self.count):
                q = i // quarter
                beside = [drift[k] for k in (q - 1, q) if 0 <= k < len(drift)]
                moving[i] &= np.logical_or.reduce(beside) if beside else False
        return moving.reshape(self.count, -1).mean(axis=1)

    @classmethod
    def read(cls, path: str, *, fps: float | None = None, still: float = 0.004, grid: int = 4, ffmpeg: str = "ffmpeg",
             ffprobe: str = "ffprobe") -> FrameSeries:
        """Every frame of a file, scaled to 192 px wide."""
        info = media.probe(path, ffprobe=ffprobe)
        height = max(8, round(WIDTH * info.height / info.width / 4) * 4)
        return cls(media.yuv_frames(path, WIDTH, height, fps=fps, ffmpeg=ffmpeg), fps or info.fps, still=still, grid=grid)

    def time(self, frame: int) -> float:
        return round(frame / self.fps, 3)

    def _jumps(self, i: int) -> float:
        """Share of the picture that changes on this frame by over twice what it changes on the frames around."""
        usual = np.median(self.step[max(1, i - 4):i + 5], axis=0)
        return float((self.step[i] > 2 * usual + 0.01).mean())

    def cuts(self, threshold: float = 0.12) -> list[int]:
        """Frames that start a new shot.

        A cut stands out from the change of the frames around it. In fast motion it doesn't: there it is the one frame whose
        detail sits in other places than the frame before, while its neighbours each follow from the frame before them. Of 132
        cuts in a music video 21 were found by that alone, and no other frame of it was. A burst of light changes the places
        for several frames in a row and is no cut, and neither is a title that appears: it changes the part it covers, where a
        cut changes over half of the picture by more than its movement did."""
        found: list[int] = []
        moved = np.append(self.scene, 1.0) < 0.5
        moved[0] = False
        for i in range(1, self.count):
            usual = np.median(self.difference[max(1, i - 8):i + 9]) + 1e-4
            d = self.difference[i]
            alone = moved[i] and not moved[i - 1] and not moved[i + 1] and self._jumps(i) > 0.55
            if (d > threshold and d > 4 * usual) or (d > 0.02 and d > 6 * usual and self.scene[i] < 0.4) or \
                    (alone and d > 0.85 * threshold and d > 2 * usual):
                if not found or i - found[-1] > 1:   # the frame after a cut that is still settling is the same cut
                    found.append(i)
        return found


def blank_stretches(s: FrameSeries, *, shortest: float = 2.0, floor: float = 0.0015, planned: Ranges = ()) -> list[Fault]:
    """Stretches with nothing on screen outside the caption band. Measured on half-second averages, so moving grain over an
    empty background still counts as empty; whole-frame freeze and black detection both miss it."""
    faults, start, planned = [], None, list(planned)
    for k, share in enumerate([*s.content, 1.0]):
        a, b = k * s.half, min((k + 1) * s.half, s.duration)
        empty = share < floor and not within(a, b, planned)
        if empty and start is None:
            start = a
        elif not empty and start is not None:
            end = min(a, s.duration)
            if end - start >= shortest - 1e-6:
                faults.append(Fault(start, f"{start:.2f}-{end:.2f}s holds nothing but its background ({end - start:.1f}s)"))
            start = None
    return faults


def odd_first_frames(s: FrameSeries, cuts: Sequence[int], *, jump: float = 0.02, planned: Ranges = (),
                     events: Sequence[float] = ()) -> list[Fault]:
    """Shots whose first frame has another colour than the second while the picture is the same: the grade was not ready. A grade
    changes the whole picture; a burst or a swing on the second frame changes part of it."""
    faults, planned = [], list(planned)
    for i in [0, *cuts]:
        t = i / s.fps
        if i + 2 >= s.count or near(t, events, 1.5 / s.fps) or within(t, t, planned):
            continue
        first = float(np.abs(s.colour[i] - s.colour[i + 1]).mean())
        after = float(np.abs(s.colour[i + 1] - s.colour[i + 2]).mean())
        everywhere = (np.abs(s.colour[i] - s.colour[i + 1]).max(axis=0) > jump / 2).mean() > 0.7
        if first > jump and first > 4 * after and everywhere and s.same[i + 1] > 0.6:
            faults.append(Fault(s.time(i), f"frame {i} ({t:.3f}s), the first of its shot, is {first * 255:.0f}/255 away in colour from "
                                           f"the second (the second to the third: {after * 255:.0f})"))
    return faults


def one_frame_spikes(s: FrameSeries, cuts: Sequence[int], *, change: float = 0.02, planned: Ranges = (),
                     events: Sequence[float] = ()) -> list[Fault]:
    """Single frames that hold something neither neighbour has: a white flash, a stray disc, a frame of another shot.

    Something small that moves fast is on one frame at any one place too, so a changed place alone proves nothing. `Pop` says
    what tells them apart. A frame of another shot can stay inside the brightness of its neighbours; its detail sits in other
    places than theirs, while theirs agree (0.14 apart at most on honest frames of two music videos, over 0.5 for most
    strangers). On the first and the last frame of a shot only a flash or a blank is found."""
    faults, planned, starts = [], list(planned), set(cuts)
    for i, pop in enumerate(s.pops):
        t = i / s.fps
        if near(t, events, 1.5 / s.fps) or within(t, t, planned):
            continue
        if pop.is_fault and pop.strength >= change and pop.stands_alone(at_cut=i in starts or i + 1 in starts):
            faults.append(Fault(s.time(i), f"frame {i} ({t:.3f}s) differs from both neighbours over {pop.share * 100:.0f}% of the "
                                           f"frame, most at {pop.across * 100:.0f}% across, {pop.down * 100:.0f}% down"))
        elif 0 < i < s.count - 1 and s.around[i] - max(s.scene[i], s.scene[i + 1]) > 0.45 and min(s.difference[i:i + 2]) > 0.02:
            faults.append(Fault(s.time(i), f"frame {i} ({t:.3f}s) is another picture than both neighbours, which show the same one"))
    return faults


def stutter(s: FrameSeries, cuts: Sequence[int], *, step: float = 0.008, planned: Ranges = ()) -> list[Fault]:
    """Moving pictures that change under a third as often as the frame rate, at a steady step (a throttled recording), and
    single frames repeated inside a steady move. Footage at half the frame rate is neither."""
    faults, planned = [], list(planned)
    edges = [0, *(c for c in cuts if s.scene[c] < 0.4), s.count]
    for start, end in zip(edges, edges[1:]):
        start += 1
        if end - start < s.fps * 0.5:
            continue
        peak, scene = s.peak[start:end], s.scene[start:end]
        run: list[int] = []
        for k in [*(k for k in range(len(peak)) if peak[k] >= step and scene[k] > 0.4), None]:
            if run and (k is None or not 3 < k - run[-1] <= s.fps / 4 or peak[run[-1] + 1:k].max() > 0.35 * step):
                gaps = np.diff(run)
                if len(run) >= 6 and (run[-1] - run[0]) / s.fps >= 1.0 and np.mean(gaps) > 3 and \
                        (np.abs(gaps - np.median(gaps)) <= max(1, 0.25 * np.median(gaps))).mean() >= 0.6:
                    a, b = s.time(start + run[0]), s.time(start + run[-1])
                    if not within(a, b, planned):
                        faults.append(Fault(a, f"{a:.2f}-{b:.2f}s moves in {s.fps / np.mean(gaps):.1f} pictures a second at {s.fps:g} "
                                               f"fps (each held {np.median(gaps):.0f} frames)"))
                run = []
            if k is not None:
                run.append(k)
        for k in range(4, len(peak) - 4):
            around = np.r_[peak[k - 4:k], peak[k + 1:k + 5]]
            usual = np.median(around)
            t = s.time(start + k)
            steady = around[2:6].min() > 0.3 * usual and (around < 0.4 * usual).sum() <= 1
            if usual > 0.004 and peak[k] < 0.08 * usual and steady and not within(t, t, planned):
                faults.append(Fault(t, f"frame {start + k} ({t:.3f}s) repeats the frame before it in the middle of a steady move"))
    return sorted(faults)


def missing_event(s: FrameSeries, time: float, *, name: str = "event", frames: int = 1, returns: bool = False) -> Fault | None:
    """A planned one-frame event (a flash, an insert, a punch-in) that is not in the file or lands on another frame.
    `returns`: the picture also has to change back after `frames`, as a flash does."""
    n = round(time * s.fps)

    def moved(k: int) -> bool:
        return 0 < k < s.count and s.peak[k] > 0.02 and s.peak[k] > 2.5 * np.median(s.peak[max(1, k - 6):k + 7])

    def there(k: int) -> bool:
        return (k == 0 or moved(k)) and (not returns or moved(k + frames))

    if there(n):
        return None
    beside = next((k for d in (1, 2, 3) for k in (n - d, n + d) if there(k)), None)
    what = "is not in the file: the frame looks like its neighbours" if beside is None else \
        f"lands on frame {beside}, {abs(beside - n)} {'late' if beside > n else 'early'}"
    return Fault(time, f"{name} at frame {n} ({time:.3f}s) {what}")


def broken_seam(s: FrameSeries, time: float) -> Fault | None:
    """A join meant to be invisible whose step is not the step of the frames either side of it."""
    n = round(time * s.fps)
    around = np.r_[s.difference[max(1, n - 3):n], s.difference[n + 1:n + 4]]
    usual = float(np.median(around)) if len(around) else 0.0
    ratio = s.difference[n] / (usual + 1e-5) if n < s.count else 0.0
    if usual <= 0.001 or 0.5 <= ratio <= 1.5:
        return None
    return Fault(time, f"the join at {time:.3f}s steps {ratio:.1f}x the frames either side of it "
                       f"({'source frames are missing' if ratio > 1 else 'a source frame is shown twice'})")


def hot_pixels(frame: np.ndarray, following: np.ndarray, *, brightest: int = 150, rise: int = 80) -> int:
    """Lone bright pixels of a full-size 8-bit luma frame that are gone in the next one. Fireflies of a path-traced render
    boil like that; stars, text and highlights stay."""
    a = frame.astype(np.int16)
    around = np.maximum.reduce([np.roll(np.roll(a, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx])
    hot = (a >= brightest) & (a - around >= rise) & (following.astype(np.int16) < a - rise)
    return int(hot[1:-1, 1:-1].sum())
