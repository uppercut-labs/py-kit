"""Words into captions: width, reading speed, pauses, sentences, and misheard phrases."""

from __future__ import annotations

from itertools import pairwise

import pytest
from uppercut_transcript import (
    CaptionStyle,
    Cue,
    TranscriptError,
    Word,
    check_cues,
    group_words,
    replace_words,
    spread_words,
    too_fast,
    wrap_lines,
)


def say(text: str, *, word_ms: int = 300, start_ms: int = 0) -> list[Word]:
    """The words of a text, one after the other. `|` is a pause of one second."""
    words: list[Word] = []
    now: int = start_ms
    for part in text.split():
        if part == "|":
            now += 1000
            continue
        words.append(Word(part, now, now + word_ms))
        now += word_ms
    return words


def texts(cues: tuple[Cue, ...]) -> list[str]:
    return [cue.text for cue in cues]


def test_a_sentence_and_a_pause_each_end_a_caption() -> None:
    cues: tuple[Cue, ...] = group_words(say('He said "stop." Then nothing | and more'))
    assert texts(cues) == ['He said "stop."', "Then nothing", "and more"]
    assert [(cue.start_ms, cue.end_ms) for cue in cues] == [(0, 900), (900, 1500), (2500, 3100)]


def test_words_are_shared_out_instead_of_leaving_one_behind() -> None:
    one_line: CaptionStyle = CaptionStyle(max_chars=34, max_lines=1, max_words=7)
    cues: tuple[Cue, ...] = group_words(
        say("You can hand a video to a coding agent and get a real edit back."), one_line
    )
    assert len(cues) == 3
    assert min(len(cue.text.split()) for cue in cues) >= 4


def test_a_comma_is_a_better_place_to_stop() -> None:
    one_line: CaptionStyle = CaptionStyle(max_chars=34, max_lines=1)
    cues: tuple[Cue, ...] = group_words(say("What makes it work is a loop, not a lucky prompt."), one_line)
    assert texts(cues) == ["What makes it work is a loop,", "not a lucky prompt."]


def test_every_limit_holds_on_a_long_run_without_marks() -> None:
    style: CaptionStyle = CaptionStyle(max_chars=20, max_lines=2, max_words=6, max_ms=1500)
    spoken: list[Word] = say(" ".join(f"{'x' * (n % 11 + 1)}" for n in range(400)))
    cues: tuple[Cue, ...] = group_words(spoken, style)
    check_cues(cues)
    assert " ".join(texts(cues)) == " ".join(word.text for word in spoken)
    for cue in cues:
        assert len(cue.lines) <= 2
        assert max(map(len, cue.lines)) <= 20
        assert len(cue.text.split()) <= 6
        assert cue.end_ms - cue.start_ms <= 1500


def test_a_word_wider_than_a_line_is_an_error_not_an_overflow() -> None:
    with pytest.raises(TranscriptError, match="wider than a line of 10"):
        group_words(say("see extraordinarily long"), CaptionStyle(max_chars=10))


def test_a_fast_caption_stays_up_into_the_pause_but_not_into_the_next_one() -> None:
    words: list[Word] = [*say("Twenty characters ok", word_ms=100), *say("Next.", start_ms=1200)]
    cues: tuple[Cue, ...] = group_words(words, CaptionStyle(max_cps=10, between_ms=50))
    assert cues[0].end_ms == 1150
    assert cues[1].end_ms == 1500 + 200
    slow_enough: tuple[Cue, ...] = group_words(words, CaptionStyle(max_cps=20))
    assert slow_enough[0].end_ms == 1000
    assert too_fast(cues, 10) == (cues[0],)
    assert too_fast(slow_enough, 20) == ()


def test_no_caption_stays_up_past_the_end() -> None:
    cues: tuple[Cue, ...] = group_words(say("The end.", word_ms=100), CaptionStyle(min_ms=2000), until_ms=900)
    assert [(cue.start_ms, cue.end_ms) for cue in cues] == [(0, 900)]


def test_words_without_length_still_make_captions_that_play() -> None:
    words: list[Word] = [Word("One.", 500, 500), Word("Two.", 500, 500), Word("Three.", 500, 800)]
    cues: tuple[Cue, ...] = group_words(words)
    check_cues(cues)
    assert texts(cues) == ["One.", "Two.", "Three."]


def test_overlapping_words_do_not_make_overlapping_captions() -> None:
    check_cues(group_words([Word("One.", 0, 900), Word("Two.", 600, 1200)]))


def test_no_words_make_no_captions() -> None:
    assert group_words([]) == ()


def test_lines_are_as_even_as_they_can_be() -> None:
    assert wrap_lines("so every graphic can land on the word it belongs to.", 42) == (
        "so every graphic can land",
        "on the word it belongs to.",
    )
    assert wrap_lines("short", 42) == ("short",)
    assert len(wrap_lines("one two three four five six seven eight", 14, 3)) == 3
    with pytest.raises(TranscriptError, match="does not fit"):
        wrap_lines("one two three four", 7, 2)


def test_many_lines_are_shared_out_at_once() -> None:
    """Trying every set of breaks for these would take hours."""
    text: str = " ".join(["ab", "abcde"] * 40)
    lines: tuple[str, ...] = wrap_lines(text, 20, 20)
    assert " ".join(lines) == text
    assert max(map(len, lines)) <= 20
    assert {len(line) for line in lines} == {17}


@pytest.mark.parametrize(
    "limits",
    [{"max_chars": 0}, {"max_words": 0}, {"gap_ms": -1}, {"max_cps": 0}, {"max_cps": float("nan")}],
)
def test_refuses_a_style_that_cannot_work(limits: dict[str, float]) -> None:
    with pytest.raises(TranscriptError):
        CaptionStyle(**limits)  # type: ignore[arg-type]  # Wrong values are the point of this test.


def test_a_text_without_word_times_shares_its_time_by_length() -> None:
    words: tuple[Word, ...] = spread_words("I understand it", 1000, 2600)
    assert [word.text for word in words] == ["I", "understand", "it"]
    assert words[0].start_ms == 1000
    assert words[-1].end_ms == 2600
    assert all(before.end_ms == after.start_ms for before, after in pairwise(words))
    assert words[1].end_ms - words[1].start_ms > 3 * (words[2].end_ms - words[2].start_ms)
    assert spread_words("  ", 0, 100) == ()
    with pytest.raises(TranscriptError):
        spread_words("a", 100, 0)


def test_puts_misheard_phrases_right() -> None:
    words: tuple[Word, ...] = replace_words(
        say("Ask Chat GPT, or cloud code. Cloud is fine"),
        [("cloud", "Claude"), ("cloud code", "Claude Code"), ("chat gpt", "ChatGPT")],
    )
    assert " ".join(word.text for word in words) == "Ask ChatGPT, or Claude Code. Claude is fine"
    assert (words[1].start_ms, words[1].end_ms) == (300, 900)
    assert (words[3].start_ms, words[3].end_ms, words[4].end_ms) == (1200, 1500, 1800)


def test_can_drop_a_phrase_and_refuses_an_empty_one() -> None:
    assert [word.text for word in replace_words(say("Um, so um yes"), [("um", "")])] == ["so", "yes"]
    for heard in ("", " , "):
        with pytest.raises(TranscriptError):
            replace_words(say("a"), [(heard, "b")])
