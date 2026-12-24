"""Every check fires where a case says it does, and nowhere else.

Each folder under cases/<guide>/ is a small project. A comment `expect: D017` marks a line that must have that finding,
and `review: D013` a line that must be listed as a place to read. The comments are removed before the run. A file that
cannot hold a comment is covered by the folder's expected.txt, one `path:line: RULE`
or `path:line: review RULE` per line.
"""

from __future__ import annotations

import re
from pathlib import Path
from shutil import copytree
from typing import Final, TypeAlias

import pytest

from uppercut_style_check import Report, check_path

CASES: Final[Path] = Path(__file__).parent / "cases"
# Settings that satisfy the config checks, for every case that is not about them.
BASELINE: Final[Path] = Path(__file__).parent / "baseline"
MARKER: Final[re.Pattern[str]] = re.compile(
    r"[ \t]*(?:\{/\*|//|#|/\*|<!--) (expect|review): ([A-Z0-9, a-z-]+?) ?(?:\*/\}|\*/|-->)?(?=\n|$)"
)

Marks: TypeAlias = list[tuple[str, int, str]]


def prepare(case: Path, root: Path) -> tuple[Marks, Marks]:
    """Copy a case without its markers and return the findings and the places to read they ask for."""
    findings: Marks = []
    reviews: Marks = []
    for file in sorted(case.rglob("*")):
        if not file.is_file():
            continue
        path: str = file.relative_to(case).as_posix()
        text: str = file.read_text(encoding="utf-8")
        if path == "expected.txt":
            for name, line, review, rule in re.findall(r"^(\S+?):(\d+): (review )?(\S+)$", text, re.MULTILINE):
                (reviews if review else findings).append((name, int(line), rule))
            continue
        for match in MARKER.finditer(text):
            target: Marks = findings if match[1] == "expect" else reviews
            target.extend((path, text.count("\n", 0, match.start()) + 1, rule) for rule in re.split(r", ?", match[2].strip()))
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(MARKER.sub("", text), encoding="utf-8", newline="\n")
    return sorted(findings), sorted(reviews)


@pytest.mark.parametrize("case", sorted(CASES.glob("*/*")), ids=lambda case: f"{case.parent.name}/{case.name}")
def test_case(case: Path, tmp_path: Path) -> None:
    if case.name != "config":
        copytree(BASELINE, tmp_path, dirs_exist_ok=True)
    findings, reviews = prepare(case, tmp_path)
    report: Report = check_path(tmp_path)
    assert [str(finding) for finding in report.findings if (finding.path, finding.line, finding.rule) not in findings] == []
    assert sorted({(finding.path, finding.line, finding.rule) for finding in report.findings}) == sorted(set(findings))
    assert sorted({(finding.path, finding.line, finding.rule) for finding in report.reviews}) == sorted(set(reviews))
    assert report.unread == ()
