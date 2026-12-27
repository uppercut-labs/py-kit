"""Write caption lines from word timings.

  caption-groups WORDS.json -o captions.srt [-o captions.vtt] [-o captions.json] [--options options.json]
                 [--max-chars 42] [--max-words 7] [--max-gap 0.6] [--min-hold 1.0] [--numbers numerals|spoken]
                 [--font FONT.ttf --px 60 --max-width 680] [--edl edl.json]

options.json holds what one recording needs: {"fixes": {"cloud code": "Claude Code"}, "keep": ["Bora Bora"],
"icons": {"3 h": ["3.svg", "h.svg"]}, "numbers": "spoken"}. --numbers on the command line wins over the file.
A fix that matches nothing exits 1 with the closest words.
"""

import argparse
import json
import os
import sys

from ._files import load_options, load_words, srt, vtt
from ._groups import group
from ._words import OptionsError


def font_measure(path, px):
    from PIL import ImageFont
    font = ImageFont.truetype(path, 100)
    return lambda text: font.getlength(text) * px / 100


def main(argv=None, prog="caption-groups"):
    ap = argparse.ArgumentParser(prog=prog, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("words"); ap.add_argument("-o", "--out", action="append", required=True); ap.add_argument("--options")
    ap.add_argument("--edl"); ap.add_argument("--max-chars", type=int, default=42); ap.add_argument("--max-words", type=int, default=7)
    ap.add_argument("--max-gap", type=float, default=0.6); ap.add_argument("--min-hold", type=float, default=1.0)
    ap.add_argument("--numbers", choices=["numerals", "spoken"], help="numerals unless the options say spoken")
    ap.add_argument("--font"); ap.add_argument("--px", type=float, default=60); ap.add_argument("--max-width", type=float, default=680)
    a = ap.parse_args(argv)
    try:
        options = load_options(a.options)
        if a.numbers:
            options["numbers"] = a.numbers == "numerals"
        lines = group(load_words(a.words, a.edl), a.max_chars, a.max_words, a.max_gap, min_hold=a.min_hold,
                      measure=font_measure(a.font, a.px) if a.font else None, max_width=a.max_width, **options)
    except OptionsError as error:
        print(f"{prog}: {error}", file=sys.stderr)
        return 1
    writers = {".srt": lambda c: srt(c, a.max_chars), ".vtt": lambda c: vtt(c, a.max_chars), ".json": lambda c: json.dumps(c, ensure_ascii=False, indent=1)}
    for path in a.out:
        write = writers.get(os.path.splitext(path)[1].lower())
        if not write:
            raise SystemExit(f"{prog}: {path}: write .srt, .vtt or .json")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(write(lines))
    short = [c for c in lines if c["end"] - c["start"] < a.min_hold - 1e-6]
    shortest = min((c["end"] - c["start"] for c in lines), default=0)
    print(f"{len(lines)} caption lines -> {', '.join(a.out)}; shortest hold {shortest:.2f} s")
    for c in short:
        print(f"  {c['start']:.2f}  up {c['end'] - c['start']:.2f} s: \"{c['text']}\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
