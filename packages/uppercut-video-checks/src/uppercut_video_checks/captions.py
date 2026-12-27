"""Caption lines against the sound they belong to."""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from ._fault import Fault


class CaptionTiming(NamedTuple):
    line: int        # index in the caption list
    start: float     # when the caption shows
    spoken: float    # when its first word is spoken
    on_pause: bool   # True when `spoken` is a measured speech onset, False when it is a transcript's word time

    @property
    def offset(self) -> float:
        return self.start - self.spoken


def _key(text: str) -> str:
    return re.sub(r"[^\w]", "", text.lower())


def speech_onsets(speech: Sequence[bool], hop: float, *, pause: float = 0.15) -> list[float]:
    """Times at which speech starts after at least `pause` seconds without any, from a speech/no-speech flag per hop."""
    on = np.asarray(speech, bool)
    steady = max(1, round(0.05 / hop))
    found, last = [], -10 ** 9
    for i in np.flatnonzero(on):
        if (i - last) * hop > pause and on[i:i + steady].mean() >= 0.8:   # 50 ms of speech, not a tick
            found.append(round(i * hop, 3))
        last = i
    return found


def caption_timing(lines: Sequence[tuple[float, float, str]], onsets: Sequence[float],
                   words: Sequence[tuple[float, float, str]] = ()) -> list[CaptionTiming]:
    """When each caption line's first word is spoken, for every line whose moment can be told.

    `words` is a transcript of the same sound. Speech recognisers stamp the first word after a pause 0.2-0.3 s early, so a
    word's time is only used to find the onset next to it. Without `words`, lines and onsets are paired by time."""
    starts = np.asarray(onsets, float)
    heard = [(a, _key(t)) for a, _, t in words if _key(t)]
    found, at = [], 0
    for n, (start, _, text) in enumerate(lines):
        if heard:
            first = next((_key(w) for w in text.split() if _key(w)), "")
            close = [(abs(t - start), k, t) for k, (t, w) in enumerate(heard[at:], at) if w == first and abs(t - start) < 2.0]
            if not close:
                continue
            _, at, spoken = min(close)
            beside = starts[(starts > spoken - 0.12) & (starts < spoken + 0.45)]
            if len(beside):
                spoken = float(beside[np.argmin(np.abs(beside - spoken))])
            found.append(CaptionTiming(n, start, spoken, bool(len(beside))))
        elif len(starts):
            spoken = float(starts[np.argmin(np.abs(starts - start))])
            mine = int(np.argmin([abs(line[0] - spoken) for line in lines])) == n   # an onset belongs to one line
            if mine and abs(spoken - start) <= 0.6:
                found.append(CaptionTiming(n, start, spoken, True))
    return found


def off_time(timing: CaptionTiming, *, early: float = 0.05, late: float = 0.15, mid_phrase: float = 0.15) -> bool:
    slack = 0.0 if timing.on_pause else mid_phrase   # a transcript's word time is that much less exact
    return not -early - slack <= timing.offset <= late + slack


def drift(timings: Sequence[CaptionTiming]) -> list[float]:
    """Median offset of the first, middle and last third of the lines that start after a pause."""
    offsets = [t.offset for t in timings if t.on_pause]
    return [float(np.median(part)) for part in np.array_split(offsets, 3) if len(part)] if offsets else []


def caption_faults(lines: Sequence[tuple[float, float, str]], timings: Sequence[CaptionTiming], *, early: float = 0.05,
                   late: float = 0.15) -> list[Fault]:
    if lines and not timings:
        return [Fault(lines[0][0], f"none of the {len(lines)} caption lines meets any speech in this file")]
    faults = [Fault(round(t.start, 2), f"'{lines[t.line][2][:40]}' shows {abs(t.offset):.2f}s {'before' if t.offset < 0 else 'after'} "
                                       f"its first word is spoken ({t.spoken:.2f}s)")
              for t in timings if off_time(t, early=early, late=late)]
    if sum(t.on_pause for t in timings) >= 9:
        for name, median in zip(("first", "middle", "last"), drift(timings)):
            if not -early <= median <= late:
                faults.append(Fault(0.0, f"the {name} third of the captions runs {median:+.2f}s against the voice"))
    return faults


def word_offsets(expected: Sequence[tuple[float, float, str]], heard: Sequence[tuple[float, float, str]], *,
                 pause: float = 0.3) -> list[tuple[float, float]]:
    """(expected time, seconds late) for every word that both lists hold, in order. The first word after a pause is left out:
    recognisers stamp it early."""
    keys = [[_key(text) for _, _, text in words] for words in (expected, heard)]
    found = []
    for block in difflib.SequenceMatcher(None, *keys, autojunk=False).get_matching_blocks():
        for i, j in zip(range(block.a, block.a + block.size), range(block.b, block.b + block.size)):
            if keys[0][i] and i and expected[i][0] - expected[i - 1][1] < pause:
                found.append((expected[i][0], heard[j][0] - expected[i][0]))
    return found


def word_time_faults(offsets: Sequence[tuple[float, float]], *, limit: float = 0.15) -> list[Fault]:
    """Words whose times run away from the plan: the 90th percentile over `limit`, or the median of any third."""
    if not offsets:
        return [Fault(0.0, "no expected word was heard")]
    late = np.array([d for _, d in offsets])
    size = float(np.percentile(np.abs(late), 90))
    faults = []
    if size > limit:
        at, worst = max(offsets, key=lambda o: abs(o[1]))
        faults.append(Fault(round(at, 2), f"one word in ten is {size:.2f}s or more from its planned time (median {np.median(late):+.2f}s; "
                                          f"worst {worst:+.2f}s at {at:.2f}s)"))
    elif len(late) >= 30:
        for name, part in zip(("first", "middle", "last"), np.array_split(late, 3)):
            if abs(np.median(part)) > limit * 2 / 3:
                faults.append(Fault(0.0, f"the {name} third of the words runs {np.median(part):+.2f}s against the plan"))
    return faults


def retime(lines: Sequence[tuple[float, float, str]], timings: Sequence[CaptionTiming], *, early: float = 0.05,
           late: float = 0.15) -> list[tuple[float, float, str]]:
    """The same captions with every late or early line moved onto its word, none overlapping the next."""
    moved = [list(line) for line in lines]
    for t in timings:
        if off_time(t, early=early, late=late):
            moved[t.line][0] = t.spoken
    for one, two in zip(moved, moved[1:]):
        one[1] = max(one[0] + 0.1, min(one[1], two[0]))
    return [(a, b, text) for a, b, text in moved]
