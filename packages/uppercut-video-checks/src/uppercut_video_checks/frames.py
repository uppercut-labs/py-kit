"""Picture faults that show between frames, measured on one pass over a small copy of every frame."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np

from . import media
from ._fault import Fault, Ranges, near, within

WIDTH = 192


def cell_means(a: np.ndarray, n: int) -> np.ndarray:
    """Mean of a (height, width) array over an n x n grid."""
    ys, xs = np.linspace(0, a.shape[0], n + 1).astype(int), np.linspace(0, a.shape[1], n + 1).astype(int)
    total = np.add.reduceat(np.add.reduceat(a, ys[:-1], axis=0), xs[:-1], axis=1)
    return total / np.outer(np.diff(ys), np.diff(xs))


def detail(a: np.ndarray) -> np.ndarray:
    """Gradient size per pixel."""
    down, across = np.gradient(a)
    return np.hypot(down, across)


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """Correlation of two detail maps: near 1 for the same picture, whatever its colour treatment."""
    a, b = a - a.mean(), b - b.mean()
    size_a, size_b = np.sqrt((a * a).sum()), np.sqrt((b * b).sum())
    if size_a < 1e-3 and size_b < 1e-3:
        return 1.0
    return float((a * b).sum() / (size_a * size_b + 1e-9))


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
        step, back, colour, same, scene, cell_change, drift = [], [], [], [], [], [], []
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
                back.append(np.zeros((16, 16)))
                same.append(1.0)
                scene.append(1.0)
            else:
                change = np.abs(y - before[0])
                difference.append(float(change.mean()))
                cell_change.append(cell_means(change, grid))
                step.append(cell_means(np.abs(coarse - before[1]), 16))
                back.append(cell_means(np.abs(coarse - earlier[1]), 16) if earlier else np.ones((16, 16)))
                same.append(likeness(sharp, before[2]))
                scene.append(likeness(now[3], before[3]))   # where the detail sits: survives a move, not a cut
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
        if n % half and content:   # a tail under half a second takes the last whole half second's reading
            content.append(content[-1])
            layouts.append(layouts[-1])
        self.count, self.half = n, half / fps
        self.duration = n / fps
        self.difference, self.luma, self.edges = np.array(difference), np.array(luma), np.array(edges)
        self.content, self.layouts = content, layouts
        self.step, self.back, self.colour = np.array(step), np.array(back), np.array(colour)
        self.same, self.scene = np.array(same), np.array(scene)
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

    def cuts(self, threshold: float = 0.12) -> list[int]:
        """Frames that start a new shot."""
        found: list[int] = []
        for i in range(1, self.count):
            usual = np.median(self.difference[max(1, i - 8):i + 9]) + 1e-4
            d = self.difference[i]
            if (d > threshold and d > 4 * usual) or (d > 0.02 and d > 6 * usual and self.scene[i] < 0.4):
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
    """Shots whose first frame has another colour than the second while the picture is the same: the grade was not ready."""
    faults, planned = [], list(planned)
    for i in [0, *cuts]:
        t = i / s.fps
        if i + 2 >= s.count or near(t, events, 1.5 / s.fps) or within(t, t, planned):
            continue
        first = float(np.abs(s.colour[i] - s.colour[i + 1]).mean())
        after = float(np.abs(s.colour[i + 1] - s.colour[i + 2]).mean())
        if first > jump and first > 4 * after and s.same[i + 1] > 0.6:
            faults.append(Fault(s.time(i), f"frame {i} ({t:.3f}s), the first of its shot, is {first * 255:.0f}/255 away in colour from "
                                           f"the second (the second to the third: {after * 255:.0f})"))
    return faults


def one_frame_spikes(s: FrameSeries, cuts: Sequence[int], *, change: float = 0.08, planned: Ranges = (),
                     events: Sequence[float] = ()) -> list[Fault]:
    """Single frames that differ from both neighbours, somewhere on the picture, while the neighbours match."""
    faults, planned, cut_frames = [], list(planned), set(cuts)
    for i in range(1, s.count - 1):
        a, b, across = s.step[i], s.step[i + 1], s.back[i + 1]
        hit = (a > change) & (b > change) & (across < 0.5 * np.minimum(a, b))
        t = i / s.fps
        if not hit.any() or near(t, events, 1.5 / s.fps) or within(t, t, planned):
            continue
        if i in cut_frames and across.mean() > 0.5 * a.mean():   # a cut: some cells look alike either side by chance
            continue
        row, column = np.unravel_index(int(np.argmax(np.where(hit, a, 0))), hit.shape)
        faults.append(Fault(s.time(i), f"frame {i} ({t:.3f}s) differs from both neighbours over {hit.mean() * 100:.0f}% of the frame, "
                                       f"most at {(column + .5) / 16 * 100:.0f}% across, {(row + .5) / 16 * 100:.0f}% down"))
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
            if usual > 0.004 and peak[k] < 0.08 * usual and around.min() > 0.5 * usual and not within(t, t, planned):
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
