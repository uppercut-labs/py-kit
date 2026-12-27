"""The gain of the bed over time, as numbers."""

from __future__ import annotations

import itertools
import math
from array import array
from collections.abc import Sequence

import pytest
from uppercut_voice_bed_mix import Ducking, Span
from uppercut_voice_bed_mix.ducking import CURVE_RATE, gain_curve, join_speech, speech_between


def curve_in_db(slot: Span, speech: Sequence[Span], cleared: Sequence[Span] = (), fades: tuple[float, float] = (0, 0)) -> list[float]:
    curve: array[float] = gain_curve(
        slot, speech=speech, cleared=cleared, ducking=Ducking(), level_db=-10, fade_in_seconds=fades[0], fade_out_seconds=fades[1]
    )
    return [20 * math.log10(gain) if gain > 0 else -math.inf for gain in curve]


def test_the_bed_is_down_before_the_first_word_and_stays_down_a_moment_after_the_last() -> None:
    level: list[float] = curve_in_db(Span(0, 10), [Span(3, 5)])
    assert level[0] == pytest.approx(-10) and level[2700] == pytest.approx(-10)
    assert level[3000] == pytest.approx(-22) and level[5300] == pytest.approx(-22)
    assert level[5700] == pytest.approx(-16, abs=0.1)
    assert level[6200] == pytest.approx(-10) and level[-1] == pytest.approx(-10)


def test_the_bed_stays_down_in_a_short_pause_and_comes_back_in_a_long_one() -> None:
    short: list[float] = curve_in_db(Span(0, 10), [Span(2, 4), Span(5.4, 7)])
    assert max(short[2000:7000]) == pytest.approx(-22)
    long: list[float] = curve_in_db(Span(0, 10), [Span(2, 4), Span(5.6, 7)])
    assert max(long[4000:5600]) == pytest.approx(-10)


def test_the_curve_never_jumps() -> None:
    level: list[float] = curve_in_db(Span(1, 9), [Span(0.5, 2), Span(4, 4.2), Span(8.5, 12)], [Span(6, 6.3)])
    assert max(abs(one - other) for one, other in itertools.pairwise(level)) < 0.4


def test_time_is_that_of_the_mix_and_not_that_of_the_bed() -> None:
    level: list[float] = curve_in_db(Span(20, 30), [Span(23, 25)])
    assert level[4 * CURVE_RATE] == pytest.approx(-22) and level[0] == pytest.approx(-10)


def test_a_slot_shorter_than_its_fades_still_starts_and_ends_at_nothing() -> None:
    level: list[float] = curve_in_db(Span(0, 1), [], fades=(2, 3))
    assert level[0] == -math.inf and level[-1] == -math.inf
    assert max(level) == pytest.approx(-10, abs=0.1)
    assert level.index(max(level)) == pytest.approx(400, abs=2)


def test_an_effect_that_clears_the_bed() -> None:
    level: list[float] = curve_in_db(Span(0, 10), [Span(4, 6)], [Span(5, 5.5)])
    assert level[4500] == pytest.approx(-22) and level[4700] == pytest.approx(-50) and level[5700] == pytest.approx(-50)


def test_speech_is_what_is_not_silent() -> None:
    assert speech_between([Span(0, 1), Span(4, 6)], 8) == (Span(1, 4), Span(6, 8))
    assert speech_between([], 8) == (Span(0, 8),)
    assert speech_between([Span(0, 8)], 8) == ()
    assert join_speech([Span(5, 6), Span(1, 4)], 1.5) == (Span(1, 6),)


def test_ducking_that_would_pump_is_refused() -> None:
    with pytest.raises(ValueError, match="pumps"):
        Ducking(release_seconds=2)
    with pytest.raises(ValueError, match="0 or more"):
        Ducking(depth_db=-3)


def test_a_bed_may_go_down_and_come_back_at_once() -> None:
    sudden: Ducking = Ducking(attack_seconds=0, hold_seconds=0, release_seconds=0)
    curve: array[float] = gain_curve(
        Span(0, 6),
        speech=[Span(2.0004, 4.0004)],
        cleared=[],
        ducking=sudden,
        level_db=0,
        fade_in_seconds=0,
        fade_out_seconds=0,
    )
    assert curve[1999] == pytest.approx(1) and curve[2001] == pytest.approx(10 ** (-12 / 20)) and curve[4002] == pytest.approx(1)
