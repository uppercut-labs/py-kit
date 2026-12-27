import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import uppercut_caption_groups as captions


def words(text, start=0.0, each=0.3, gap=0.05):
    out, t = [], start
    for token in text.split():
        out.append({"text": token, "start": round(t, 3), "end": round(t + each, 3)})
        t += each + gap
    return out


def said(text, **options):
    return " ".join(c["text"] for c in captions.group(words(text), **options))


class NumberTests(unittest.TestCase):
    def test_spoken_numbers_become_numerals(self):
        for spoken, written in {
            "it costs three dollars and 63 cents today": "it costs $3.63 today",
            "version six .1 is one dollar": "version 6.1 is $1",
            "six .1 one dollars": "6.1 $1",
            "Opus five point five, wins": "Opus 5.5, wins",
            "two and a half hours": "2.5 hours",
            "in twenty twenty six we grew fifty percent": "in 2026 we grew 50%",
            "a hundred and five people": "105 people",
            "twelve thousand three hundred": "12,300",
            "five million views": "5 million views",
            "twenty-one takes of the third scene": "21 takes of the 3rd scene",
            "eighty x faster one-to-one": "80× faster 1-to-1",
            "one two, three": "one 2, 3",
        }.items():
            self.assertEqual(said(spoken), written)

    def test_words_that_only_look_like_numbers_stay(self):
        for text in ("this one is the cheapest one", "wait a second", "First, open it", "no one knows", "a 30 second clip"):
            self.assertEqual(said(text), text)

    def test_numbers_can_stay_as_spoken(self):
        self.assertEqual(said("three dollars", numbers=False), "three dollars")


class GroupTests(unittest.TestCase):
    def test_a_name_and_a_split_number_never_break(self):
        for width in range(12, 40):
            lines = [c["text"] for c in captions.group(words("we flew to Bora Bora with Opus 5 .5 on the old laptop again"), max_chars=width)]
            for unit in ("Bora Bora", "Opus 5.5"):
                self.assertTrue(any(unit in line for line in lines), (width, lines))

    def test_kept_phrases_and_fixes(self):
        lines = captions.group(words("open cloud code and press start now please"), max_chars=16,
                               fixes={"cloud code": "Claude Code"}, keep=["press start"])
        self.assertTrue(any("Claude Code" in c["text"] for c in lines))
        self.assertTrue(any("press start" in c["text"] for c in lines))

    def test_lines_fit_and_do_not_end_on_the(self):
        lines = captions.group(words("we opened the door of the house and then the dog ran to the big red car"), max_chars=20)
        for c in lines:
            self.assertLessEqual(len(c["text"]), 20)
        self.assertFalse([c["text"] for c in lines[:-1] if c["text"].endswith((" the", " a"))])

    def test_a_line_that_flies_past_joins_its_neighbour(self):
        fast = words("Yes.", 0, 0.3) + words("It works now.", 0.35, 0.3)
        self.assertEqual([c["text"] for c in captions.group(fast)], ["Yes. It works now."])
        self.assertEqual(len(captions.group(fast, min_hold=0.2)), 2)

    def test_every_caption_of_fast_speech_holds_a_second(self):
        fast = words("so I asked it for six songs and it found all of them. Then it checked. And they all match.", 0, 0.14, 0.02)
        for c in captions.group(fast, max_chars=24):
            self.assertGreaterEqual(c["end"] - c["start"], 1.0 - 1e-6, c["text"])

    def test_captions_never_overlap(self):
        lines = captions.group(words("one two three four five six. seven eight nine ten eleven twelve"), max_chars=12)
        for a, b in zip(lines, lines[1:]):
            self.assertLessEqual(a["end"], b["start"])

    def test_a_long_pause_ends_the_line(self):
        self.assertEqual(len(captions.group(words("so then") + words("we left", 3.0))), 2)

    def test_notation_becomes_pictures(self):
        line = captions.group(words("then hit three h, twice"), icons={"3 h": ["n/3.svg", "n/h.svg"]})[0]
        self.assertEqual([w.get("icons") for w in line["words"] if w.get("icons")], [["n/3.svg", "n/h.svg"]])

    def test_right_to_left_lines_keep_their_order(self):
        line = captions.group(words("مرحبا بكم في القناة"))[0]
        self.assertEqual(line["text"], "مرحبا بكم في القناة")
        self.assertEqual(captions.direction(line["text"]), "rtl")
        self.assertEqual(captions.direction("5 שלום"), "rtl")
        self.assertEqual(captions.direction("Hello"), "ltr")


class CutTests(unittest.TestCase):
    def test_a_new_cut_moves_every_caption_without_a_new_words_file(self):
        source = words("drop this sentence. Keep this one here.")
        edl = {"fps": 60, "keep": [{"in": 1.0, "out": 2.5}]}
        kept = captions.retime(source, edl)
        self.assertEqual(" ".join(w["text"] for w in kept), "Keep this one here.")
        self.assertAlmostEqual(kept[0]["start"], source[3]["start"] - 1.0, places=3)

    def test_burned_and_subtitle_lines_are_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "w.json")
            Path(src).write_text(json.dumps(words("it was six .1 seconds. مرحبا")), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "uppercut_caption_groups", src, "-o", f"{d}/c.srt", "-o", f"{d}/c.json", "-o", f"{d}/c.vtt"],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            srt = Path(d, "c.srt").read_text(encoding="utf-8")
            for c in json.loads(Path(d, "c.json").read_text(encoding="utf-8")):
                self.assertIn(c["text"], srt)
            self.assertIn("00:00:00,000 --> ", srt)
