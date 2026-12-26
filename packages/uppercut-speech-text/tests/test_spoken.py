import pytest

from uppercut_speech_text import differences, spoken

READINGS = {
    "It is C++ and C#.": "It is C plus plus and C sharp.",
    "Back in 1991.": "Back in nineteen ninety-one.",
    "In 1905, 2009 and 2026.": "In nineteen oh five, two thousand nine and twenty twenty-six.",
    "It raised $3.2 billion.": "It raised three point two billion dollars.",
    "Pay $200 or $3.50.": "Pay two hundred dollars or three dollars and fifty cents.",
    "Written in VB6 on GPUs.": "Written in V B six on G P Us.",
    "Opus is 40 times faster.": "Opus is forty times faster.",
    "About 50% of 1,234 files.": "About fifty percent of one thousand two hundred thirty-four files.",
    "Version 5.4 needs 16 GB.": "Version five point four needs sixteen gigabytes.",
    "A 4K master at 60 fps.": "A four K master at sixty frames per second.",
    "The 1990s and the 21st one.": "The nineteen nineties and the twenty-first one.",
    "Fast\u2014and cheap.": "Fast, and cheap.",
    "Fast \u2014 and cheap.": "Fast, and cheap.",
    "Takes 10\u201320 minutes.": "Takes ten to twenty minutes.",
    "Meet at 3:30 PM.": "Meet at three thirty P M.",
    "Call `BuildDeck` in **program.vb**.": "Call build deck in program dot vb.",
    "It is 40x faster.": "It is forty times faster.",
    "NEVER stop.": "NEVER stop.",
    "GPT-5.6 runs H.264 at 1080p60.": "G P T five point six runs H two sixty-four at ten eighty P sixty.",
}


@pytest.mark.parametrize(("written", "expected"), READINGS.items())
def test_readings(written, expected):
    assert spoken(written) == expected


def test_every_number_reads_back_as_itself():
    numbers = [*range(0, 2130), 5000, 12_005, 99_999, 100_000, 1_000_001, 250_000_000]
    texts = [str(n) for n in numbers] + [f"{n:,}" for n in numbers] + ["0.5", "2.0", "10.25", "1.2.3", "$1", "$45,000",
             "$1.5 million", "1920x1080", "16:9", "3:00 PM", "10:05", "'90s", "2010s", "2000s", "3rd", "30th", "112th", "100th", "#1"]
    wrong = [(t, spoken(t)) for t in texts if any(d["kind"] == "real" for d in differences(spoken(f"at {t} now"), f"at {t} now"))]
    assert wrong == []


def test_a_glossary_reading_wins_and_other_text_is_untouched():
    glossary = {"terms": [{"canonical": "Kemeny", "variants": [], "why": "name", "spoken": "KEM uh nee"},
                          {"canonical": "SQL", "variants": [], "why": "term", "spoken": "sequel"}]}
    assert spoken("Ask Kemeny about SQL.", glossary) == "Ask KEM uh nee about sequel."
    assert spoken("Nothing here changes.", glossary) == "Nothing here changes."
