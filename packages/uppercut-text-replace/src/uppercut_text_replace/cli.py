from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

from ._replace import Edit, ReplaceError, apply_edits, plan_edits
from ._script import parse_script

_BLOCKS = """\
Edits are read from standard input:

  text-replace notes.md <<'EOF'
  <<<<<<< OLD
  the text that is there now
  ======= NEW
  the text to put in its place
  >>>>>>> END
  EOF

Repeat the block for more edits. '*** FILE other.md' before a block changes the file.
'<<<<<<< OLD x3' expects exactly three matches. An empty NEW part deletes the lines.
Exit status: 0 done, 1 an edit did not match and nothing was written, 2 wrong usage.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="text-replace",
        description="Replace exact text in files, all or nothing.",
        epilog=_BLOCKS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("file", nargs="?", help="the file to edit")
    parser.add_argument("--old", help="the text to replace, instead of standard input")
    parser.add_argument("--new", help="the text to put in its place, with --old")
    parser.add_argument("--count", type=int, default=1, help="how many times --old must occur (default 1)")
    parser.add_argument("--dry-run", action="store_true", help="print the diff and write nothing")
    options = parser.parse_args(argv)
    if (options.old is None) != (options.new is None):
        parser.error("--old and --new go together")
    if options.old is not None and options.file is None:
        parser.error("--old needs a file")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if options.old is not None:
            edits = [Edit(options.file, options.old, options.new, options.count)]
        else:
            edits = parse_script(sys.stdin.buffer.read().decode("utf-8"), options.file)
        if options.dry_run:
            for path, (before, after) in plan_edits(edits).items():
                sys.stdout.write(_diff(path, before, after))
            return 0
        changed = apply_edits(edits)
    except (ReplaceError, UnicodeDecodeError) as error:
        print(f"text-replace: {error}. Nothing was written.", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"text-replace: could not write {error.filename}: {error.strerror}", file=sys.stderr)
        return 1
    for path in changed:
        print(f"{path}: changed")
    if not changed:
        print("no change: the new text is the same as the old")
    return 0


def _diff(path: Path, before: bytes, after: bytes) -> str:
    old, new = (data.decode("utf-8", "replace").replace("\r\n", "\n").splitlines() for data in (before, after))
    lines = difflib.unified_diff(old, new, str(path), str(path), lineterm="")
    return "".join(f"{line}\n" for line in lines)
