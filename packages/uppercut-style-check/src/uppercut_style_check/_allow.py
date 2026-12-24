"""Allowances written in the source: `style-allow: D017 the reason`, for one line or, with -file, the whole file."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ._model import Finding, Source

_ALLOW: Final[re.Pattern[str]] = re.compile(
    r"(?://|#|/\*|<!--|\*|--)\s*style-allow(-file)?:\s*([A-Z]+\d{3}(?:\s*,\s*[A-Z]+\d{3})*)\b[\s:]*(.*?)\s*(?:\*/|-->)?\s*$"
)
_COMMENT_LINE: Final[re.Pattern[str]] = re.compile(r"^\s*(?://|#(?!\[|!\[|include|define|if|pragma)|/\*|\*|<!--|\{/\*)")
RULE: Final[str] = "style-allow"


@dataclass
class Allowance:
    """One allowance: the rule it names, the line it covers (None for the file) and whether a finding used it."""

    path: str
    line: int
    rule: str
    covers: int | None
    is_used: bool = False


def _covered_line(lines: list[str], index: int, start: int) -> int:
    """The line an allowance covers: its own when code comes first, else the next line that is not a comment."""
    if lines[index][:start].strip(" \t{"):
        return index + 1
    for later in range(index + 1, len(lines)):
        if lines[later].strip() and not _COMMENT_LINE.match(lines[later]):
            return later + 1
    return index + 1


def read_allowances(source: Source) -> tuple[list[Allowance], list[Finding]]:
    """The allowances in a file, and a finding for each one that gives no reason."""
    allowances: list[Allowance] = []
    problems: list[Finding] = []
    if "style-allow" not in source.text:
        return allowances, problems
    lines: list[str] = source.lines
    for index, line in enumerate(lines):
        match: re.Match[str] | None = _ALLOW.search(line)
        # An odd number of quotes before it means the text sits inside a string, not a comment.
        if match is None or line[: match.start()].count('"') % 2 == 1:
            continue
        if len(match[3].split()) < 3:
            problems.append(Finding(source.path, index + 1, RULE, "give the reason after the rule number, in a few words"))
        covers: int | None = None if match[1] else _covered_line(lines, index, match.start())
        allowances.extend(Allowance(source.path, index + 1, rule, covers) for rule in re.findall(r"[A-Z]+\d{3}", match[2]))
    return allowances, problems


def apply_allowances(findings: list[Finding], allowances: list[Allowance]) -> list[Finding]:
    """The findings no allowance covers. Marks every allowance that covered one."""
    kept: list[Finding] = []
    for finding in findings:
        covering: list[Allowance] = [
            allowance
            for allowance in allowances
            if allowance.path == finding.path and allowance.rule == finding.rule and allowance.covers in (None, finding.line)
        ]
        for allowance in covering:
            allowance.is_used = True
        if not covering:
            kept.append(finding)
    return kept
