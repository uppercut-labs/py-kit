import json

import pytest

from uppercut_speech_text import GlossaryError, differences, load_glossary, main, normalise

# (script, heard): a percentage limit lets each of these through, because one word is a small share of a sentence.
WRONG = [
    ("You should never delete the lock file while another job is still running.",
     "You should delete the lock file while another job is still running."),
    ("The console did every one of its position sums in fixed point.",
     "The console did every one of its position sums and fixed point."),
    ("But the hardware rounds every position to a whole pixel.", "The hardware rounds every position to a whole pixel."),
    ("Vertices snap to the nearest pixel on every single frame drawn.",
     "Virkities snap to the nearest pixel on every single frame drawn."),
    ("The setup runs Qwen on the machine that sits under your desk.",
     "The setup runs quinn on the machine that sits under your desk."),
    ("It costs $200 a year.", "It costs $300 a year."),
    ("It takes 15 seconds.", "It takes 50 seconds."),
    ("We're ready.", "Were ready."),
    ("It can run.", "It can't run."),
]
SAME = [
    ("It costs two hundred dollars.", "It costs $200."),
    ("That was nineteen ninety one.", "That was 1991."),
    ("They raised three point two billion dollars.", "They raised $3.2 billion."),
    ("Opus five point four is out.", "Opus 5.4 is out."),
    ("It is written in C plus plus.", "It is written in C++."),
    ("It covers fifty percent.", "It covers 50 %."),
    ("Images two point oh arrived.", "Images 2 .0 arrived."),
    ("Twenty twenty six was busy.", "2026 was busy."),
    ("In nineteen oh five and two thousand nine.", "In 1905 and 2009."),
    ("The nineteen nineties, one thousand nine hundred ninety-one.", "The 1990s, 1991."),
    ("A hundred and five gigabytes.", "105 GB."),
    ("Between one hundred and two hundred frames.", "Between 100 and 200 frames."),
    ("Three dollars and fifty cents.", "$3.50."),
    ("The twenty first of May.", "The 21st of May."),
    ("Run the Q A pass in V B six.", "Run the QA pass in VB6."),
    ("The time stamp is wrong.", "The timestamp is wrong."),
    ("Meet at three P M.", "Meet at 3 p.m."),
    ("The disk holds two hundred thousand files.", "The disk holds 200K files."),
    ("A four K master.", "A 4K master."),
    ("Forty times faster.", "40x faster."),
    ("Open Program dot V B.", "Open program.vb."),
    ("Their colour is grey.", "There color is gray."),
    ("G P T five runs H two sixty-four.", "GPT-5 runs H.264."),
    ("Is it 1080p at sixty frames?", "Is it 1080 P at 60 frames?"),
    ("It's the dog\u2019s caf\u00e9.", "Its the dogs cafe."),
]


def real(script, heard, glossary=None):
    return [d for d in differences(script, heard, glossary) if d["kind"] == "real"]


@pytest.mark.parametrize(("script", "heard"), WRONG)
def test_one_wrong_word_is_real(script, heard):
    assert real(script, heard), normalise(heard)


@pytest.mark.parametrize(("script", "heard"), SAME)
def test_the_same_speech_written_another_way_is_not(script, heard):
    assert real(script, heard) == [] and real(heard, script) == [], (normalise(script), normalise(heard))


def test_a_difference_names_both_sides_and_its_place():
    assert differences("never delete it", "delete it") == [{"kind": "real", "expected": "never", "heard": "", "at": 0}]
    assert differences("over there now", "over their now") == [{"kind": "spelling", "expected": "there", "heard": "their", "at": 1}]


def test_a_glossary_variant_is_spelling_and_a_missing_term_is_real():
    glossary = {"terms": [{"canonical": "Claude Code", "variants": ["cloud code"], "why": "name"},
                          {"canonical": "Kemeny", "variants": [], "why": "name", "spoken": "KEM uh nee"}]}
    assert [d["kind"] for d in differences("Open Claude Code first.", "Open cloud code first.", glossary)] == ["spelling"]
    assert real("Open Claude Code first.", "Open code first.", glossary)
    assert real("Ask Kemeny.", "Ask kem uh nee.", glossary) == []


def test_a_glossary_file_is_checked(tmp_path):
    path = tmp_path / "glossary.json"
    good = {"canonical": "Qwen", "variants": ["quen"], "why": "name"}
    path.write_text(json.dumps({"terms": [good]}), encoding="utf-8")
    assert load_glossary(path)["terms"] == [good] and load_glossary(None) == {"terms": []}
    for bad, named in (({**good, "why": ""}, "why"), ({**good, "variants": "quen"}, "variants"), ({**good, "spoken": " "}, "spoken")):
        path.write_text(json.dumps({"terms": [bad]}), encoding="utf-8")
        with pytest.raises(GlossaryError, match=named):
            load_glossary(path)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(GlossaryError, match="terms array"):
        load_glossary(path)


def test_command_line(tmp_path, capsys):
    assert main(["compare", "It costs $200.", "It costs two hundred dollars."]) == 0
    assert main(["compare", "Never delete it.", "Delete it."]) == 1
    assert "'never' heard as ''" in capsys.readouterr().out
    assert main(["say", "In 1991."]) == 0
    assert capsys.readouterr().out == "In nineteen ninety-one.\n"
    assert main(["say", "x", "--glossary", str(tmp_path / "missing.json")]) == 2
