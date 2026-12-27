"""The words: one spelling for both sides, and a name for each difference."""

from __future__ import annotations

import pytest
from uppercut_speech_check import (
    Limits,
    LineResult,
    ScriptLine,
    SpeechCheckError,
    SpeechReport,
    best_take,
    check_speech,
    compare,
    normalise,
)
from uppercut_transcript import Word


def say(text: str) -> list[Word]:
    """A word every half second."""
    return [Word(word, number * 500, number * 500 + 400) for number, word in enumerate(text.split())]


def found(script: str, heard: str, **options: dict[str, str]) -> list[tuple[str, str, str]]:
    """Every difference as kind, expected and heard."""
    result: tuple[LineResult, ...] = compare([ScriptLine("1", script)], say(heard), **options)
    return [(item.kind, item.expected, item.heard) for item in result[0].differences]


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("1,024", "one thousand twenty four"),
        ("1024", "one thousand and twenty-four"),
        ("150 units", "one hundred fifty units"),
        ("150", "one hundred and fifty"),
        ("in 1991.", "in nineteen ninety-one."),
        ("the 1990s", "the nineteen nineties"),
        ("2024", "two thousand twenty four"),
        ("2024", "twenty twenty-four"),
        ("1905", "nineteen oh five"),
        ("2009", "two thousand and nine"),
        ("$3.63", "three dollars and sixty three cents"),
        ("$3 million", "three million dollars"),
        ("1.5 million", "one point five million"),
        ("version 2.0", "version two point oh"),
        ("50%", "fifty per cent"),
        ("50 %", "fifty percent"),
        ("the 21st", "the twenty-first"),
        ("20-second clip", "twenty second clip"),
        ("a hundred", "100"),
        ("10K", "ten thousand"),
        ("68K", "sixty-eight thousand"),
        ("at 4:30", "at four thirty"),
        ("C# and C++", "C sharp and C plus plus"),
        ("program.vb on .NET", "program dot vb on dot net"),
        ("the U.S.", "the U S"),
        ("G T E", "GTE"),
        ("caf\u00e9", "cafe"),
        ("Q&A", "Q and A"),
        ("Okay, all right", "ok alright"),
        ("this one's", "this 1's"),
    ],
)
def test_the_same_speech_has_one_spelling(one: str, other: str) -> None:
    assert found(one, other) == []
    assert found(other, one) == []


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("one two three, twenty people", ["1", "2", "3", "20", "people"]),
        ("two and three and four hundred", ["2", "and", "3", "and", "400"]),
        ("a cat and I", ["a", "cat", "and", "i"]),
        ("... !", []),
        ("$", []),
    ],
)
def test_numbers_and_letters_are_not_joined_too_far(text: str, tokens: list[str]) -> None:
    assert [token.text for token in normalise(text.split())] == tokens


@pytest.mark.parametrize("script", ["the time stamp is", "a rom explorer named BuildDeck", "sub-pixel"])
def test_other_spacing_is_not_a_difference(script: str) -> None:
    heard: str = script.replace("time stamp", "timestamp").replace("BuildDeck", "build deck").replace("-", "")
    assert found(script, heard) == []


@pytest.mark.parametrize(
    ("script", "heard", "expected"),
    [
        ("we sold sixteen units", "we sold sixty units", [("changed", "sixteen", "sixty")]),
        ("the small red box", "the red box", [("missing", "small", "")]),
        ("you can hand it over", "you can you can hand it over", [("repeated", "", "you can")]),
        ("you can hand it over", "you can ha you can hand it over", [("repeated", "", "you can ha")]),
        ("it is done", "it is done it is done", [("repeated", "", "it is done")]),
        ("so it works", "so um it works", [("extra", "", "um")]),
        ("here is the fix", "here's the fix", [("contraction", "here is", "here's")]),
        ("it doesn't move", "it does not move", [("contraction", "doesn't", "does not")]),
        ("you can't stop", "you cannot stop", [("contraction", "can't", "cannot")]),
        ("it rasterises lines", "it rasterizes lines", [("spelling", "rasterises", "rasterizes")]),
        ("put it in the queue", "put it in the cue", [("spelling", "queue", "cue")]),
        ("asked Kemeny about it", "asked Kimmeny about it", [("name", "Kemeny", "Kimmeny")]),
        ("asked Kemeny about it", "asked about it", [("missing", "Kemeny", "")]),
        ("Kemeny's idea", "kemeny idea", [("spelling", "Kemeny's", "kemeny")]),
        ("not on the timestamp today", "not on a time stamp today", [("changed", "the", "a")]),
    ],
)
def test_names_each_difference(script: str, heard: str, expected: list[tuple[str, str, str]]) -> None:
    assert found(script, heard) == expected


def test_a_first_word_is_a_name_only_when_told() -> None:
    script: list[ScriptLine] = [ScriptLine("1", "Kintora is fun")]
    assert compare(script, say("kintorra is fun"))[0].differences[0].kind == "spelling"
    assert compare(script, say("kintorra is fun"), names=["Kintora"])[0].differences[0].kind == "name"


def test_an_accepted_spelling_counts_as_the_word() -> None:
    assert found("ask Claude Code now", "ask cloud code now", same_as={"cloud code": "Claude Code"}) == []
    assert found("ask Claude Code now", "ask cloud code now") == [("name", "Claude", "cloud")]


def test_differences_say_when_and_belong_to_their_line() -> None:
    script: list[ScriptLine] = [
        ScriptLine("a", "One small step."),
        ScriptLine("b", "Two big ones."),
        ScriptLine("c", "End."),
    ]
    lines: tuple[LineResult, ...] = compare(script, say("one step um two big big ones"))
    assert [(line.line.identifier, line.heard) for line in lines] == [
        ("a", "one step um"),
        ("b", "two big big ones"),
        ("c", ""),
    ]
    assert [(d.kind, d.start_ms) for line in lines for d in line.differences] == [
        ("missing", 500),
        ("extra", 1000),
        ("repeated", 2500),
        ("missing", 3400),
    ]
    assert (lines[1].start_ms, lines[1].end_ms, lines[2].start_ms) == (1500, 3400, None)
    assert lines[0].error_rate == pytest.approx(2 / 3)


def test_only_real_differences_fail() -> None:
    script: list[str] = ["Put it in the queue.", "It is here."]
    assert check_speech(script, say("put it in the um cue it is here")).passed
    report: SpeechReport = check_speech(script, say("put it in the queue it's here"))
    assert [result.line.identifier for result in report.failed] == ["2"]
    assert check_speech(
        script, say("put it in the queue it's here"), limits=Limits(allowed=frozenset({"contraction"}))
    ).passed


def test_a_long_run_of_words_nobody_wrote_fails() -> None:
    assert check_speech(["The end."], say("the end thanks for watching")).passed
    assert not check_speech(["The end."], say("the end thanks for watching this one")).passed


def test_an_error_rate_forgives_a_word_but_never_a_name() -> None:
    script: list[str] = ["We asked Kemeny about the very first machine that day"]
    loose: Limits = Limits(max_error_rate=0.15)
    assert check_speech(script, say("we asked Kemeny about a very first machine that day"), limits=loose).passed
    assert not check_speech(script, say("we asked Kenny about the very first machine that day"), limits=loose).passed
    assert not check_speech(script, say("we asked Kemeny about a first machine"), limits=loose).passed


def test_hearing_nothing_fails_every_line_and_no_script_is_an_error() -> None:
    report: SpeechReport = check_speech(["One.", "", "Two."], [])
    assert len(report.failed) == len(report.lines) == 2
    assert [difference.expected for line in report.lines for difference in line.differences] == ["One.", "Two."]
    for script in ([], [" "], ["..."]):
        with pytest.raises(SpeechCheckError, match="no words"):
            check_speech(script, say("hello"))


def test_a_long_script_with_one_wrong_word_is_found_quickly() -> None:
    script: list[str] = [f"Line number {n} talks about thing {n * 7}." for n in range(500)]
    heard: list[str] = " ".join(script).split()
    heard[1500] = "wrong"
    report: SpeechReport = check_speech(script, say(" ".join(heard)))
    assert sum(len(line.differences) for line in report.lines) == 1


def test_the_best_take_says_the_script_and_keeps_the_pace() -> None:
    def take(heard: str, pace: float) -> SpeechReport:
        report: SpeechReport = check_speech(["one small step"], say(heard))
        return SpeechReport(report.lines, report.failed, (), pace)

    takes: dict[str, SpeechReport] = {
        "01": take("one step", 160),
        "02": take("one small step", 190),
        "03": take("one small step", 150),
        "04": take("one small step", 170),
    }
    assert best_take(takes) == "03"
    assert best_take(takes, target_wpm=185) == "02"
    with pytest.raises(SpeechCheckError):
        best_take({})


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("It is 5 GB.", "It is five gigabytes."),
        ("10-20 people came", "ten to twenty people came"),
        ("a 16:9 frame", "a sixteen by nine frame"),
        ("It runs at 60 fps now.", "It runs at sixty frames per second now."),
        ("It is 40x faster.", "It is forty times faster."),
        ("Dr. Smith called.", "Doctor Smith called."),
    ],
)
def test_units_ranges_and_titles_are_no_mistakes(one: str, other: str) -> None:
    assert check_speech([one], say(other)).passed
    assert check_speech([other], say(one)).passed


def test_a_real_mistake_beside_a_unit_is_still_found() -> None:
    assert found("It is 5 GB large.", "It is six gigabytes large.") != []
    assert not check_speech(["It is 5 GB large."], say("It is six gigabytes large.")).passed
    assert not check_speech(["It runs at 60 fps now."], say("It runs at sixty frames now.")).passed


def test_a_name_that_came_out_as_a_word_that_sounds_the_same_is_still_a_name() -> None:
    assert found("We asked Wood about it", "we asked would about it") == [("name", "Wood", "would")]
