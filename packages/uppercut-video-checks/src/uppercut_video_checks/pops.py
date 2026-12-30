"""Tell a one-frame fault from fast motion, on small luma frames around 192 px wide.

The pop of a pixel is how far its value lies outside the range of the frame before and the frame after. A one-frame fault pops,
and so does anything small that moves fast: with a short shutter it is at each place for one frame only. Four things tell them
apart, and none of them needs to know what kind of footage it is:

- A mover pops on the frames either side too, a little further along. A fault is on one frame.
- What moved is in both neighbours as well, beside the place where it pops.
- A mover that rests before and after its jump leaves one place and lands in another, so the two neighbours differ over about
  twice the area that pops. Behind a fault the shot runs on.
- A mover drags its surroundings along (blur, a limb, a body), so the picture changes right outside the popped shape. A fault
  ends at its own edge.
- A fault is one thing laid over the picture: the shape itself is even, or it changes the picture evenly. A limb with its
  shading, over a detailed background, is neither.

A blank needs none of that: both neighbours have detail over a large box, and the frame has nothing there.

Measured on 7,274 frames of two music videos filmed inside games, where a rule that only compared a place with its neighbours
reported 1,400 faults. This one reports a single frame, a real white flash. What it cannot see: a small pop no stronger than
the honest ones beside it, and a small shape that touches the border of the picture, where things enter."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from ._grid import cell_means, detail, likeness

SPAN = 3              # frames looked at on each side
REACH = 30, 40        # how far down and across a mover is looked for, in places two pixels apart
SMALL, LARGE = 6, 40  # sides of the boxes a pop is averaged over; the whole frame is the third size
# Per size: the pop that grain and an encoder leave (less in a larger box), and the score that makes a fault. The highest honest
# scores were 0.64, 0.89 and 0.56; the faintest real fault, a dark panel that was blank for one frame, scored 1.16.
SMALL_FLOOR, SMALL_LIMIT = 0.02, 0.67
LARGE_FLOOR, LARGE_LIMIT = 0.002, 1.05
WHOLE_FLOOR, WHOLE_LIMIT = 0.0005, 0.75
BLANK = 0.05          # detail left in a blank, as a share of the poorer neighbour's
BESIDE = 0.1          # how far, as a share of its pop, a shape may differ from its twin in a neighbour
LEAST_DETAIL = 0.016  # what the neighbours need for that to mean something


class Pop(NamedTuple):
    """What one frame holds that neither neighbour has."""

    score: float = 0.0      # 1 and over is a fault, if the frames either side are one shot
    strength: float = 0.0   # mean pop where it is strongest, 0-1
    share: float = 0.0      # share of the frame that pops
    across: float = 0.0
    down: float = 0.0
    step: float = 0.0       # the smaller of the two steps to the neighbours, over the whole frame
    skip: float = 0.0       # the step from the frame before to the frame after
    alike: float = 1.0      # whether those two hold their detail in the same places, 0-1
    blank: bool = False     # it holds nothing where both of them have a picture

    @property
    def is_fault(self) -> bool:
        return self.score >= 1

    def stands_alone(self, *, at_cut: bool) -> bool:
        """Neither neighbour belongs with it. That takes neighbours from one shot (at a cut, only when the frame itself is the
        stranger there) or a blank where both of them have a picture."""
        return self.skip < 0.65 * self.step or (not at_cut and self.alike > 0.4) or self.blank


def box_means(a: np.ndarray, side: int) -> np.ndarray:
    """Mean over every side x side box, at every second place."""
    total = np.zeros((a.shape[0] + 1, a.shape[1] + 1))
    np.cumsum(np.cumsum(a, axis=0, dtype=float), axis=1, out=total[1:, 1:])
    return ((total[side:, side:] - total[:-side, side:] - total[side:, :-side] + total[:-side, :-side]) / side ** 2)[::2, ::2]


def pop_of(before: np.ndarray, frame: np.ndarray, after: np.ndarray) -> np.ndarray:
    return np.maximum(np.maximum(frame - np.maximum(before, after), np.minimum(before, after) - frame), 0)


def grow(mask: np.ndarray, times: int = 1) -> np.ndarray:
    for _ in range(times):
        wider = mask.copy()
        wider[1:] |= mask[:-1]
        wider[:-1] |= mask[1:]
        wider[:, 1:] |= mask[:, :-1]
        wider[:, :-1] |= mask[:, 1:]
        mask = wider
    return mask


def one_piece(frame: np.ndarray, pop: np.ndarray, before: np.ndarray, after: np.ndarray, top: int, left: int) -> float:
    """1 for an even shape with a quiet edge, towards 0 for one that is uneven or whose surroundings change as well.
    0 when it touches the border or when both neighbours have it a little further along."""
    spot = pop[top:top + SMALL, left:left + SMALL]
    y, x = np.unravel_index(int(spot.argmax()), spot.shape)
    y, x, around = y + top, x + left, 4 * SMALL
    y0, x0 = max(y - around, 0), max(x - around, 0)
    cut = np.s_[y0:y + around + 1, x0:x + around + 1]
    near, moves = pop[cut], np.maximum(np.abs(frame[cut] - before[cut]), np.abs(after[cut] - frame[cut]))
    strong = near > 0.5 * pop[y, x]
    shape = np.zeros_like(strong)
    shape[y - y0, x - x0] = True
    size = 0
    while size != (size := int(shape.sum())):
        shape = grow(shape) & strong
    rows, columns = np.flatnonzero(shape.any(axis=1)) + y0, np.flatnonzero(shape.any(axis=0)) + x0
    if rows[0] == 0 or columns[0] == 0 or rows[-1] == pop.shape[0] - 1 or columns[-1] == pop.shape[1] - 1:
        return 0.0
    inside, ring = near[shape], grow(shape, 4) & ~grow(shape, 2)
    edge = float(moves[ring].mean() / inside.mean()) if ring.any() else 1.0
    own = frame[cut][shape]
    whole = max(0.0, 1 - edge) * max(0.0, 1 - float(min(inside.std(), own.std()) / inside.mean())) ** 3
    ys, xs = np.nonzero(shape)
    ys, xs = ys + y0, xs + x0
    came = lambda: all(is_beside(frame, f, ys, xs) for f in (before, after))
    left = lambda: all(is_beside(f, frame, ys, xs) for f in (before, after))   # stepped aside for a frame: its background pops
    return 0.0 if whole and (came() or left()) else whole


def is_beside(frame: np.ndarray, there: np.ndarray, ys: np.ndarray, xs: np.ndarray) -> bool:
    """The pixels (ys, xs) of the frame sit elsewhere in a neighbour, at a place where the frame shows something else."""
    pick = np.linspace(0, len(ys) - 1, min(len(ys), 120)).astype(int)
    ys, xs = ys[pick, None, None], xs[pick, None, None]
    down, across = np.mgrid[-REACH[0]:REACH[0] + 1:2, -REACH[1]:REACH[1] + 1:2]
    y, x = ys + down, xs + across
    inside = (y >= 0) & (y < frame.shape[0]) & (x >= 0) & (x < frame.shape[1])
    y, x = y.clip(0, frame.shape[0] - 1), x.clip(0, frame.shape[1] - 1)
    pop = np.abs(frame[ys, xs] - there[ys, xs])
    off = np.where(inside & (np.abs(there[y, x] - frame[y, x]) > 0.05), np.minimum(np.abs(there[y, x] - frame[ys, xs]), pop), pop)
    return bool(off.mean(axis=0).min() < BESIDE * pop.mean())


def is_blank(before: np.ndarray, frame: np.ndarray, after: np.ndarray, pops: np.ndarray) -> bool:
    """A large box that pops holds nothing, while both neighbours have a picture there."""
    held, left = (box_means(detail(f), LARGE) for f in (before, after)), box_means(detail(frame), LARGE)
    poorer = np.minimum(*held)
    return bool(((left < BLANK * poorer) & (poorer >= LEAST_DETAIL) & (pops > 0.5 * pops.max())).any())


def find_pop(frames: Sequence[np.ndarray], i: int) -> Pop:
    """The strongest pop of frames[i], judged against up to SPAN frames on each side."""
    if not 0 < i < len(frames) - 1:
        return Pop()
    at = lambda k: frames[min(max(k, 0), len(frames) - 1)]
    before, frame, after = at(i - 1), at(i), at(i + 1)
    pop = pop_of(before, frame, after)
    first, last = np.abs(frame - before), np.abs(after - frame)
    sides = pop_of(at(i - 2), before, frame), pop_of(frame, after, at(i + 2))
    skips = np.abs(after - before), np.abs(before - at(i - 3)), np.abs(at(i + 3) - after)
    height, width = pop.shape

    def honest(pops: np.ndarray, maps: Sequence[np.ndarray], place: tuple[slice, slice]) -> float:
        """How strongly movement near a place pops: on the frames either side, or as a jump from rest to rest."""
        left, right, now, earlier, later = (m[place] for m in maps)
        beside = max(left.max(), right.max())
        jumped = now.sum() >= 1.5 * pops[place].sum()
        return float(max(beside, now.max() - max(earlier.max(), later.max())) if jumped else beside)

    mean = pop.mean(keepdims=True)
    near = honest(mean, [m.mean(keepdims=True) for m in (*sides, *skips)], np.s_[:, :])
    blank = False
    scores = [(float(mean.item() / np.sqrt(near + WHOLE_FLOOR) / WHOLE_LIMIT), float(mean.item()), 0.5, 0.5)]
    for side, count, floor, limit in ((LARGE, 1, LARGE_FLOOR, LARGE_LIMIT), (SMALL, 6, SMALL_FLOOR, SMALL_LIMIT)):
        if side > min(height, width):
            continue
        means, maps = box_means(pop, side), None
        left = means.copy()
        for _ in range(count):
            row, column = np.unravel_index(int(left.argmax()), left.shape)
            strength = float(left[row, column])
            if strength < limit * np.sqrt(floor):   # not a fault even with nothing moving near it
                break
            maps = maps or [box_means(m, side) for m in (*sides, *skips)]
            reach = tuple(slice(max(0, at - r // 2), at + r // 2 + 1) for at, r in ((row, REACH[0]), (column, REACH[1])))
            score = strength / np.sqrt(honest(means, maps, reach) + floor) / limit
            if side == LARGE and is_blank(before, frame, after, means):
                blank, score = True, max(score, 1.0)
            if side == SMALL and score >= 1:
                score *= one_piece(frame, pop, before, after, 2 * row, 2 * column)
            scores.append((float(score), strength, (2 * column + side / 2) / width, (2 * row + side / 2) / height))
            left[max(0, row - side):row + side + 1, max(0, column - side):column + side + 1] = 0
    score, strength, across, down = max(scores)
    if score < 1:
        return Pop(score, strength)
    return Pop(score, strength, float((pop > 0.5 * strength).mean()), across, down, float(min(first.mean(), last.mean())),
               float(skips[0].mean()), likeness(cell_means(detail(before), 10), cell_means(detail(after), 10)), blank)

