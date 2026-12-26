"""`uppercut-speech-text compare EXPECTED HEARD` and `uppercut-speech-text say TEXT`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ._compare import differences
from ._glossary import GlossaryError, load_glossary
from ._spoken import spoken


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="uppercut-speech-text", description="Compare a script with a transcript, or print the line a voice should read.")
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser("compare", help="print every difference; exit 1 when a word was changed, dropped or added")
    compare.add_argument("expected")
    compare.add_argument("heard")
    say = commands.add_parser("say", help="print the spoken form of a written line")
    say.add_argument("text")
    for command in (compare, say):
        command.add_argument("--glossary", help="JSON file with a terms array")
    args = parser.parse_args(argv)
    try:
        glossary = load_glossary(args.glossary)
    except GlossaryError as error:
        print(error, file=sys.stderr)
        return 2
    if args.command == "say":
        print(spoken(args.text, glossary))
        return 0
    found = differences(args.expected, args.heard, glossary)
    for d in found:
        print(f"{d['kind']:8} word {d['at']}: {d['expected']!r} heard as {d['heard']!r}")
    return 1 if any(d["kind"] == "real" for d in found) else 0
