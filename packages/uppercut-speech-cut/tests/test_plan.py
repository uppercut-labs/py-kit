"""What goes and where the cuts land, on recordings with sound at known times."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Final, TypeAlias

import pytest
from uppercut_speech_check import Levels, read_levels
from uppercut_speech_cut import CutRules, Piece, Plan, SpeechCutError, plan_cut
from uppercut_transcript import Word

from .media import words_at, write_talk

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg and ffprobe"
)

Bursts: TypeAlias = Sequence[tuple[int, int]]
Measure: TypeAlias = Callable[[Bursts, int], Levels]
MS: Final[Fraction] = Fraction(1000)


@pytest.fixture
def measure(tmp_path: Path) -> Measure:
    def measured(bursts: Bursts, duration_ms: int) -> Levels:
        return read_levels(write_talk(tmp_path / "talk.wav", bursts, duration_ms))

    return measured


def row(*lengths: int, gap: int = 100, start: int = 500) -> list[tuple[int, int]]:
    """Bursts of these lengths, one after the other. A negative length is a longer gap."""
    bursts: list[tuple[int, int]] = []
    now: int = start
    for length in lengths:
        if length < 0:
            now += -length - gap
            continue
        bursts.append((now, now + length))
        now += length + gap
    return bursts


def spans(plan: Plan) -> list[tuple[int, int]]:
    return [(part.start, part.end) for part in plan.cut.parts if isinstance(part, Piece)]


def text(plan: Plan) -> str:
    return " ".join(word.text for word in plan.words)


def test_shortens_long_pauses_and_both_ends(measure: Measure) -> None:
    levels: Levels = measure([(2000, 3000), (3500, 4000), (6000, 7000)], 9000)
    plan: Plan = plan_cut((), levels, MS)
    assert spans(plan) == [(1800, 4150), (5850, 7500)]
    assert [(r.start_ms, r.end_ms, r.reason) for r in plan.removed] == [
        (0, 1800, "silence at the start"),
        (4150, 5850, "pause"),
        (7500, 9000, "silence at the end"),
    ]
    as_it_is: CutRules = CutRules(max_pause_ms=None, lead_ms=None, tail_ms=None)
    assert spans(plan_cut((), levels, MS, as_it_is)) == [(0, 9000)]


def test_edges_are_whole_frames_that_never_cut_into_a_word(measure: Measure) -> None:
    fps: Fraction = Fraction(30000, 1001)
    levels: Levels = measure([(2000, 3000), (6000, 7000)], 9000)
    for start, end in spans(plan_cut((), levels, fps, CutRules(keep_pause_ms=0, lead_ms=0, tail_ms=0))):
        assert start * 1000 / fps <= 2000 or 3000 <= start * 1000 / fps <= 6000
        assert 3000 <= end * 1000 / fps <= 3000 + 34 or end * 1000 / fps >= 7000


@pytest.mark.parametrize("off_ms", [0, 90, -80])
def test_takes_out_a_filler_even_when_word_times_are_off(measure: Measure, off_ms: int) -> None:
    bursts: list[tuple[int, int]] = row(400, 400, -300, 300, -300, 400, 400)
    words: list[Word] = words_at("we go um right now", bursts, off_ms=off_ms)
    plan: Plan = plan_cut(words, measure(bursts, 3600), MS)
    assert text(plan) == "we go right now"
    assert plan.removed[1].text == "um"
    um: tuple[int, int] = bursts[2]
    assert not any(start < um[1] and um[0] < end for start, end in spans(plan))
    for index in (0, 1, 3, 4):
        assert any(start <= bursts[index][0] and bursts[index][1] <= end for start, end in spans(plan))
    assert plan.hard_cuts_ms == ()


def test_only_suggests_a_filler_that_runs_into_the_next_word(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = [(500, 900), (1100, 1400), (1400, 1900)]
    plan: Plan = plan_cut(words_at("so um yes", bursts), measure(bursts, 2500), MS)
    assert text(plan) == "so um yes"
    assert [(removal.reason, removal.text) for removal in plan.suggested] == [("filler", "um")]


@pytest.mark.parametrize(
    ("said", "left"),
    [
        ("Hello. The first step let me start that again the first step is this.", "Hello. the first step is this."),
        ("Hello. We go left. Sorry, let me start again. We go right.", "Hello. We go right."),
        ("Hello. We go left. Scratch that. You go right.", "Hello. You go right."),
        ("Hello. We go left. Um, sorry. Cut that.", "Hello."),
        ("Hello. Take two of these. They cut that off.", "Hello. Take two of these. They cut that off."),
        ("Um, uh, let me start over. Hello there.", "Hello there."),
    ],
)
def test_takes_back_what_the_speaker_took_back(measure: Measure, said: str, left: str) -> None:
    bursts: list[tuple[int, int]] = row(*[200] * len(said.split()), gap=120)
    plan: Plan = plan_cut(words_at(said, bursts), measure(bursts, bursts[-1][1] + 600), MS)
    assert text(plan) == left


def test_a_restart_without_a_word_about_it_is_suggested_or_cut(measure: Measure) -> None:
    said: str = "The first step is the. The first step is the. The first step is this. Then rest."
    bursts: list[tuple[int, int]] = row(*[200] * len(said.split()), gap=120)
    levels: Levels = measure(bursts, bursts[-1][1] + 600)
    words: list[Word] = words_at(said, bursts)
    plan: Plan = plan_cut(words, levels, MS)
    assert text(plan) == said
    assert [removal.text for removal in plan.suggested] == ["The first step is the."] * 2
    assert text(plan_cut(words, levels, MS, CutRules(restarts="cut"))) == "The first step is this. Then rest."
    assert plan_cut(words, levels, MS, CutRules(restarts="ignore")).suggested == ()


def test_a_marked_part_goes_by_its_words(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = row(400, -300, 400, 400, -300, 400)
    levels: Levels = measure(bursts, 3500)
    words: list[Word] = words_at("one two three four", bursts)
    plan: Plan = plan_cut(words, levels, MS, remove=[(1250, 1950)])
    assert text(plan) == "one four"
    assert plan.hard_cuts_ms == ()
    assert spans(plan) == [(300, 1050), (2250, 3300)]
    exact: Plan = plan_cut((), levels, MS, CutRules(lead_ms=None, tail_ms=None), remove=[(1250, 1950)])
    assert spans(exact) == [(0, 1250), (1950, 3500)]


def test_nothing_touches_a_protected_part(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = [(500, 900), (3000, 3300), (3500, 4000)]
    words: list[Word] = words_at("one um two", bursts)
    levels: Levels = measure(bursts, 4400)
    assert spans(plan_cut(words, levels, MS, protect=[(800, 3400)])) == [(300, 4400)]
    assert text(plan_cut(words, levels, MS, protect=[(800, 3400)])) == "one um two"
    assert spans(plan_cut(words, levels, MS, protect=[(1500, 2000)])) == [(300, 1050), (1500, 2000), (3400, 4400)]


def test_selected_parts_play_in_the_order_given(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = row(400, -400, 400, 400, -400, 400)
    levels: Levels = measure(bursts, 3600)
    words: list[Word] = words_at("one two three four", bursts)
    plan: Plan = plan_cut(words, levels, MS, select=[(2400, 3100), (600, 800)])
    assert text(plan) == "four one"
    assert spans(plan) == [(2450, 3150), (350, 1050)]
    overlap: Plan = plan_cut(words, levels, MS, select=[(600, 1700), (1400, 2900)])
    assert text(overlap) == "one two three four"
    assert overlap.cut.frames < 3600


def test_reports_a_cut_through_sound(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = [(500, 1000), (1000, 1500), (1500, 2000)]
    plan: Plan = plan_cut(words_at("one two three", bursts), measure(bursts, 2500), MS, remove=[(1100, 1400)])
    assert text(plan) == "one three"
    assert len(plan.hard_cuts_ms) == 2


def test_a_scrap_of_noise_between_two_cuts_goes_too_but_a_short_word_stays(measure: Measure) -> None:
    bursts: list[tuple[int, int]] = [(500, 900), (1900, 1960), (3000, 3400)]
    levels: Levels = measure(bursts, 4000)
    tight: CutRules = CutRules(keep_pause_ms=100)
    assert spans(plan_cut(words_at("one two", [bursts[0], bursts[2]]), levels, MS, tight)) == [(300, 950), (2950, 3900)]
    assert (1850, 2010) in spans(plan_cut(words_at("one no two", bursts), levels, MS, tight))


def test_says_why_it_cannot_cut(measure: Measure, tmp_path: Path) -> None:
    noisy: Levels = read_levels(write_talk(tmp_path / "noisy.wav", [(500, 900)], 1500, room_db=-30))
    with pytest.raises(SpeechCutError, match="there is no silence to cut in"):
        plan_cut((), noisy, MS)
    assert spans(plan_cut((), noisy, MS, CutRules(silence_db=-25))) == [(300, 1400)]
    with pytest.raises(SpeechCutError, match="nothing in the recording is louder"):
        plan_cut((), measure([], 1000), MS)
    good: Levels = measure([(500, 900)], 1500)
    with pytest.raises(SpeechCutError, match="nothing is left"):
        plan_cut((), good, MS, remove=[(0, 1500)])
    with pytest.raises(SpeechCutError, match="not a part"):
        plan_cut((), good, MS, remove=[(900, 500)])
    with pytest.raises(SpeechCutError):
        CutRules(max_pause_ms=200, keep_pause_ms=300)
