"""When the bed goes down for the voice, and how: the gain of a bed over time, as plain numbers."""

from __future__ import annotations

import math
from array import array
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from uppercut_media_check import Span

CURVE_RATE: Final[int] = 1000
"""Gain values per second. ffmpeg draws the line between them."""
CLEARED_DB: Final[float] = 40.0
CLEAR_LEAD_SECONDS: Final[float] = 0.3
CLEAR_RAMP_SECONDS: Final[float] = 0.15
CLEAR_TAIL_SECONDS: Final[float] = 0.2
CLEAR_RELEASE_SECONDS: Final[float] = 0.8


@dataclass(frozen=True)
class Ducking:
    """How the bed makes room for the voice.

    The bed is down before the first word, because the ramp ends where the speech starts. It stays down in pauses
    shorter than `shortest_gap_seconds`, so it does not pump between sentences.
    """

    depth_db: float = 12.0
    attack_seconds: float = 0.25
    hold_seconds: float = 0.3
    release_seconds: float = 0.8
    shortest_gap_seconds: float = 1.5

    def __post_init__(self) -> None:
        if self.depth_db < 0 or min(self.attack_seconds, self.hold_seconds, self.release_seconds) < 0:
            raise ValueError("the depth and the times of ducking are 0 or more")
        if self.shortest_gap_seconds < self.attack_seconds + self.hold_seconds + self.release_seconds:
            raise ValueError("shortest_gap_seconds must leave time for hold, release and attack, or the bed pumps")


def join_speech(spans: Iterable[Span], shortest_gap_seconds: float) -> tuple[Span, ...]:
    """Speech in order, with the pauses closed that are too short for the bed to come back."""
    joined: list[Span] = []
    for span in sorted(spans):
        if joined and span.start - joined[-1].end < shortest_gap_seconds:
            joined[-1] = Span(joined[-1].start, max(joined[-1].end, span.end))
        else:
            joined.append(span)
    return tuple(joined)


def speech_between(silences: Sequence[Span], duration_seconds: float) -> tuple[Span, ...]:
    """The parts of a voice track that are not silent."""
    spans: list[Span] = []
    at: float = 0.0
    for silence in silences:
        if silence.start > at:
            spans.append(Span(at, silence.start))
        at = max(at, silence.end)
    if at < duration_seconds:
        spans.append(Span(at, duration_seconds))
    return tuple(spans)


def gain_curve(
    slot: Span,
    *,
    speech: Sequence[Span],
    cleared: Sequence[Span],
    ducking: Ducking,
    level_db: float,
    fade_in_seconds: float,
    fade_out_seconds: float,
) -> array[float]:
    """The gain of a bed at every 1/CURVE_RATE second of its slot, as a factor.

    `speech` pulls the bed down by the depth, and `cleared` nearly to nothing. Both are in the time of the whole mix.
    """
    count: int = max(1, math.ceil(slot.seconds * CURVE_RATE)) + 1
    down: array[float] = array("d", bytes(8 * count))
    for span in join_speech(speech, ducking.shortest_gap_seconds):
        held: Span = Span(span.start - slot.start, span.end + ducking.hold_seconds - slot.start)
        _pull_down(down, held, ducking.depth_db, ducking.attack_seconds, ducking.release_seconds)
    for span in cleared:
        held = Span(span.start - CLEAR_LEAD_SECONDS - slot.start, span.end + CLEAR_TAIL_SECONDS - slot.start)
        _pull_down(down, held, CLEARED_DB, CLEAR_RAMP_SECONDS, CLEAR_RELEASE_SECONDS)
    # In a slot too short for both fades, each gets its share. A fade that started before the slot would leave a jump.
    fades: float = fade_in_seconds + fade_out_seconds
    share: float = min(1.0, slot.seconds / fades) if fades > 0 else 1.0
    fade_in: float = fade_in_seconds * share
    fade_out: float = fade_out_seconds * share
    curve: array[float] = array("f")
    for index in range(count):
        at: float = index / CURVE_RATE
        rise: float = min(1.0, at / fade_in) if fade_in > 0 else 1.0
        fall: float = min(1.0, max(0.0, slot.seconds - at) / fade_out) if fade_out > 0 else 1.0
        curve.append(min(rise, fall) * 10 ** ((level_db - down[index]) / 20))
    return curve


def _pull_down(down: array[float], held: Span, depth_db: float, attack: float, release: float) -> None:
    first: int = max(0, math.floor((held.start - attack) * CURVE_RATE))
    last: int = min(len(down) - 1, math.ceil((held.end + release) * CURVE_RATE))
    for index in range(first, last + 1):
        at: float = index / CURVE_RATE
        share: float = 1.0
        if at < held.start:
            share = 1 - (held.start - at) / attack if attack > 0 else 0.0
        elif at > held.end:
            share = 1 - (at - held.end) / release if release > 0 else 0.0
        down[index] = max(down[index], depth_db * share)
