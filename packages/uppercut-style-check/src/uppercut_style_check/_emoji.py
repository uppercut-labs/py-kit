"""Finds emoji written as characters, escapes, entities or CSS code points."""

from __future__ import annotations

import re
from typing import Final

# Characters Unicode shows as emoji by default, any character followed by the emoji selector, and the pictograph planes.
_BASIC: Final[str] = (
    "\u231a\u231b\u23e9-\u23ec\u23f0\u23f3\u25fd\u25fe\u2614\u2615\u2648-\u2653\u267f\u2693\u26a1\u26aa\u26ab\u26bd\u26be"
    "\u26c4\u26c5\u26ce\u26d4\u26ea\u26f2\u26f3\u26f5\u26fa\u26fd\u2705\u270a\u270b\u2728\u274c\u274e\u2753-\u2755\u2757"
    "\u2795-\u2797\u27b0\u27bf\u2b1b\u2b1c\u2b50\u2b55"
)
_LITERAL: Final[re.Pattern[str]] = re.compile(
    f"[{_BASIC}]|[^\\s\\w#*]\ufe0f|[\U0001f004\U0001f0cf\U0001f18e\U0001f191-\U0001f19a\U0001f1e6-\U0001f1ff\U0001f201"
    "\U0001f21a\U0001f22f\U0001f232-\U0001f23a\U0001f250\U0001f251\U0001f300-\U0001f64f\U0001f680-\U0001f6ff"
    "\U0001f7e0-\U0001f7f0\U0001f900-\U0001f9ff\U0001fa70-\U0001faff]"
)
_ESCAPED: Final[re.Pattern[str]] = re.compile(
    r"\\u\{1[fF][0-9a-fA-F]{3}\}|\\u[dD]83[c-eC-E]\\u[dD][c-fC-F][0-9a-fA-F]{2}|&#[xX]1[fF][0-9a-fA-F]{3};|&#12[789]\d{3};"
    r"|\\0?1[fF][0-9a-fA-F]{3}\b|\\u\{?(?:2705|274[cC]|2728|2[bB]50|26[aA]1)\}?"
)


def emoji_lines(text: str) -> list[int]:
    """The 0-based offsets in lines of every emoji in the text, one entry per line that holds any."""
    found: set[int] = set()
    for pattern in (_LITERAL, _ESCAPED):
        for match in pattern.finditer(text):
            found.add(text.count("\n", 0, match.start()))
    return sorted(found)
