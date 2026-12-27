"""Where things land after a cut: words, captions, chapters and takes."""

from __future__ import annotations

from fractions import Fraction
from itertools import pairwise
from typing import Final

import pytest
from uppercut_speech_cut import (
    Chapter,
    Cut,
    Gap,
    Piece,
    Placed,
    SpeechCutError,
    at_times,
    chapter_list,
    cut_chapters,
    cut_cues,
    cut_words,
    in_a_row,
    join_cuts,
)
from uppercut_transcript import Cue, Word

# 0-1 s and 3-5 s of a talk, at 25 frames a second.
CUT: Final[Cut] = Cut(Fraction(25), (Piece("talk", 0, 25), Piece("talk", 75, 125)))


def test_words_move_with_their_piece() -> None:
    words: list[Word] = [
        Word("stays", 200, 800, 0.9),
        Word("over", 900, 1300),
        Word("edge", 700, 1200),
        Word("gone", 1500, 2500),
        Word("early", 2800, 3400),
        Word("late", 4000, 4200),
    ]
    assert cut_words(CUT, words) == (
        Word("stays", 200, 800, 0.9),
        Word("edge", 700, 1000),
        Word("early", 1000, 1400),
        Word("late", 2000, 2200),
    )
    assert cut_words(CUT, words, source="other") == ()


def test_words_follow_pieces_that_were_put_in_another_order() -> None:
    swapped: Cut = Cut(Fraction(25), (Piece("talk", 75, 125), Gap(25), Piece("talk", 0, 25)))
    assert cut_words(swapped, [Word("a", 0, 400), Word("b", 3000, 3400)]) == (Word("b", 0, 400), Word("a", 3000, 3400))


def test_a_thousand_pieces_do_not_drift() -> None:
    ntsc: Fraction = Fraction(30000, 1001)
    many: Cut = Cut(ntsc, tuple(Piece("talk", 7 * n, 7 * n + 1) for n in range(1000)))
    middle: Fraction = (7 * 999 + Fraction(1, 2)) * 1000 / ntsc
    found: tuple[Word, ...] = cut_words(many, [Word("last", int(middle) - 5, int(middle) + 5)])
    assert found[0].start_ms == pytest.approx(999.5 * 1001 / 30 - 5, abs=1.5)
    assert many.duration_ms == round(1000 * 1001 / 30)


def test_captions_shrink_with_what_was_cut_out_of_them() -> None:
    cues: list[Cue] = [
        Cue(500, 1100, ("a",)),
        Cue(1100, 3100, ("b",)),
        Cue(800, 4800, ("c", "d")),
        Cue(2900, 4000, ("e",)),
    ]
    assert cut_cues(CUT, cues) == (Cue(500, 1000, ("a",)), Cue(800, 2800, ("c", "d")), Cue(1000, 2000, ("e",)))


def test_a_chapter_starts_at_what_is_left_of_it() -> None:
    chapters: list[Chapter] = [Chapter(0, "Intro"), Chapter(1000, "Gone"), Chapter(2500, "Main"), Chapter(4000, "End")]
    assert cut_chapters(CUT, chapters) == (Chapter(0, "Intro"), Chapter(1000, "Main"), Chapter(2000, "End"))


def test_prints_a_chapter_list_only_when_youtube_would_read_it() -> None:
    good: list[Chapter] = [Chapter(0, "Intro"), Chapter(59_999, "One"), Chapter(3_600_500, "Two & more")]
    assert chapter_list(good, 3_700_000) == "0:00 Intro\n0:59 One\n1:00:00 Two & more\n"
    for chapters, end, says in (
        (good[:2], 3_700_000, "three chapters"),
        (good[1:] + good[:1], 3_700_000, "at 0:00"),
        (good, 3_605_000, "Two & more"),
        ([], 0, "three chapters"),
    ):
        with pytest.raises(SpeechCutError, match=says):
            chapter_list(chapters, end)


def test_takes_in_a_row() -> None:
    laid: Cut = in_a_row({"a": 1000, "b": 501}, Fraction(100), lead_ms=200, gap_ms=400, tail_ms=300)
    assert laid.parts == (Gap(20), Piece("a", 0, 100), Gap(40), Piece("b", 0, 51), Gap(30))
    assert cut_words(laid, [Word("hi", 100, 200)], source="b") == (Word("hi", 1700, 1800),)


def test_takes_at_their_own_times() -> None:
    takes: list[Placed] = [Placed("b", 500, 2000), Placed("a", 1000, 0)]
    assert at_times(takes, until_ms=3000).parts == (Piece("a", 0, 1000), Gap(1000), Piece("b", 0, 500), Gap(500))
    assert at_times([Placed("a", 1000, 0), Placed("b", 500, 1000)]).frames == 1500
    with pytest.raises(SpeechCutError, match="b starts 1 ms before the take in front of it ends"):
        at_times([Placed("a", 1000, 0), Placed("b", 500, 999)])
    with pytest.raises(SpeechCutError, match="run 1 ms past the end"):
        at_times(takes, until_ms=2499)


def test_joins_cuts_of_several_recordings() -> None:
    other: Cut = Cut(Fraction(25), (Piece("two", 0, 10),))
    joined: Cut = join_cuts([CUT, Gap(5), other])
    assert joined.frames == 90
    assert cut_words(joined, [Word("x", 0, 100)], source="two") == (Word("x", 3200, 3300),)
    with pytest.raises(SpeechCutError, match="same frame rate"):
        join_cuts([CUT, Cut(Fraction(30), other.parts)])
    with pytest.raises(SpeechCutError, match="same frame rate"):
        join_cuts([])


def test_refuses_pieces_that_cannot_play() -> None:
    for part in (Piece("a", 5, 5), Piece("a", -1, 5), Gap(0)):
        with pytest.raises(SpeechCutError):
            Cut(Fraction(25), (part,))
    with pytest.raises(SpeechCutError):
        Cut(Fraction(0), ())


def test_placed_parts_touch() -> None:
    placed: list[tuple[int, int]] = [(at, at + part.frames) for at, part in join_cuts([CUT, Gap(3), CUT]).placed()]
    assert all(before[1] == after[0] for before, after in pairwise(placed))
