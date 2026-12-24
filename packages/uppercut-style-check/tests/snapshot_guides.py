"""Rewrites tests/guides/*.json from the published guides: python tests/snapshot_guides.py <starter-pack>/content/style."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Final

from uppercut_style_check import GUIDES

_FENCE: Final[re.Pattern[str]] = re.compile(r"^(```|~~~)([a-z]+)\n(.*?)^\1$", re.DOTALL | re.MULTILINE)
_LANGUAGES: Final[frozenset[str]] = frozenset(
    {"ts", "tsx", "js", "python", "rust", "kotlin", "swift", "dart", "gdscript", "c", "cpp"}
)


def snapshot(text: str) -> dict[str, object]:
    """The guide's version, rule headings and code examples, each marked as one to follow or one to avoid."""
    version: re.Match[str] | None = re.search(r"^version: (\S+)$", text, re.MULTILINE)
    rules: list[dict[str, str]] = []
    examples: list[dict[str, str]] = []
    for section in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        heading: re.Match[str] | None = re.match(r"([A-Z]+\d{3}) — (.+)\n", section)
        rule: str = heading[1] if heading is not None else ""
        if heading is not None:
            rules.append({"id": rule, "title": heading[2]})
        avoid: int = section.find("\nAvoid:")
        for fence in _FENCE.finditer(section):
            if fence[2] in _LANGUAGES:
                kind: str = "avoid" if 0 <= avoid < fence.start() else "do"
                examples.append({"rule": rule, "kind": kind, "language": fence[2], "code": fence[3]})
    return {"version": version[1] if version is not None else "", "rules": rules, "examples": examples}


def main() -> None:
    """Write one snapshot per guide."""
    source: Path = Path(sys.argv[1])
    target: Path = Path(__file__).parent / "guides"
    target.mkdir(exist_ok=True)
    for guide in GUIDES:
        text: str = (source / f"{guide}.md").read_text(encoding="utf-8")
        body: str = json.dumps(snapshot(text), indent=1, ensure_ascii=False)
        (target / f"{guide}.json").write_text(f"{body}\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
