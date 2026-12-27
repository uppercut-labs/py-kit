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


class SplitTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "t.json").write_text(json.dumps(data), encoding="utf-8")
            return captions.load_words(f"{d}/t.json")

    def test_a_split_address_is_one_word(self):
        self.assertEqual(said("find them at example .com."), "find them at example.com.")
        self.assertEqual(said("put it in the .env file"), "put it in the .env file")
        self.assertEqual(said("get a .dev address"), "get a .dev address")

    def test_a_transcript_says_which_tokens_belong_together(self):
        tokens = [[0, 0.3, " at", 1], [0.3, 0.6, " node", 1], [0.6, 0.8, ".js", 1], [0.8, 1.0, " and", 1], [1.0, 1.2, "/or", 1], [1.2, 1.5, " .env", 1]]
        for data in ({"segments": [{"words": tokens}]}, {"segments": [{"text": "at"}], "words": tokens}, tokens):
            got = self.load(data)
            self.assertEqual([w["text"] for w in got], ["at", "node.js", "and/or", ".env"])
            self.assertEqual((got[1]["start"], got[1]["end"]), (0.3, 0.8))

    def test_words_without_leading_spaces_stay_apart(self):
        self.assertEqual([w["text"] for w in self.load(words("open .env and /or"))], ["open", ".env", "and", "/or"])
        self.assertEqual([w["text"] for w in self.load(words("wait -time", gap=0.5))], ["wait", "-time"])

    def test_words_under_other_keys_join_too(self):
        got = captions.join_split([{"w": " example", "s": 0, "e": 1}, {"w": ".com.", "s": 1, "e": 2}], "w", "e")
        self.assertEqual(got, [{"w": " example.com.", "s": 0, "e": 2}])


class OptionTests(unittest.TestCase):
    def run_it(self, options, *args, text="You only need three tools"):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "w.json").write_text(json.dumps(words(text)), encoding="utf-8")
            Path(d, "o.json").write_text(json.dumps(options), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "uppercut_caption_groups", f"{d}/w.json", "-o", f"{d}/c.srt", "--options", f"{d}/o.json", *args],
                               capture_output=True, text=True, encoding="utf-8")
            return r.returncode, r.stdout + r.stderr, Path(d, "c.srt").read_text(encoding="utf-8") if r.returncode == 0 else ""

    def test_a_fix_applies_whatever_the_split(self):
        for text in ("go to exam ple.com. now", "go to example . com. now", "go to example.com. now", "go to example .com. now"):
            self.assertEqual(said(text, fixes={"example.com": "Example.com"}), "go to Example.com. now")

    def test_a_fix_written_against_the_caption_applies(self):
        self.assertEqual(said("only three tools", fixes={"3 tools": "three tools"}), "only three tools")

    def test_a_fix_that_matches_nothing_fails_and_names_the_closest_words(self):
        with self.assertRaisesRegex(captions.OptionsError, 'closest are "three tools" at 1.05 s'):
            captions.group(words("You only need three tools"), fixes={"three tulls": "four tools"})
        code, out, _ = self.run_it({"fixes": {"three tulls": "three tools!"}})
        self.assertEqual(code, 1)
        self.assertIn("o.json matches nothing", out)
        self.assertNotIn("Traceback", out)

    def test_a_fix_whose_words_are_right_already_passes(self):
        with self.assertLogs("uppercut_caption_groups", "WARNING"):
            self.assertEqual(said("three tools", fixes={"three tulls": "three tools"}, numbers=False), "three tools")

    def test_numbers_come_from_the_file_unless_the_command_says(self):
        self.assertIn("3 tools", self.run_it({})[2])
        self.assertIn("three tools", self.run_it({"numbers": "spoken"})[2])
        self.assertIn("3 tools", self.run_it({"numbers": "spoken"}, "--numbers", "numerals")[2])
        for wrong, hint in (({"numbers": "words"}, "numerals or spoken"), ({"fix": {}}, "the keys are fixes, icons, keep, numbers")):
            code, out, _ = self.run_it(wrong)
            self.assertEqual(code, 1)
            self.assertIn(hint, out)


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
