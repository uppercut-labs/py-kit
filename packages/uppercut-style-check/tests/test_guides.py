"""The rule tables match the published guides, and the guides' own examples pass."""

from __future__ import annotations

import json
import re
from pathlib import Path
from shutil import copytree
from typing import Final

import pytest

from uppercut_style_check import GUIDES, Guide, Report, check_path, guide_rules

HERE: Final[Path] = Path(__file__).parent
FILE_NAMES: Final[dict[str, str]] = {
    "ts": "example.ts",
    "tsx": "example.tsx",
    "js": "example.mjs",
    "python": "example.py",
    "rust": "example.rs",
    "kotlin": "example/Example.kt",
    "swift": "Example.swift",
    "dart": "example.dart",
    "gdscript": "example.gd",
    "c": "example.c",
    "cpp": "example.cpp",
}
# An example shows one rule, so these other rules may point at what the fragment leaves out.
FRAGMENT_RULES: Final[dict[str, frozenset[str]]] = {}


def snapshot(guide: Guide) -> dict[str, list[dict[str, str]]]:
    stored: dict[str, list[dict[str, str]]] = json.loads((HERE / "guides" / f"{guide}.json").read_text(encoding="utf-8"))
    return stored


@pytest.mark.parametrize("guide", GUIDES)
def test_rule_table_matches_the_guide(guide: Guide) -> None:
    published: list[tuple[str, str]] = [(rule["id"], rule["title"]) for rule in snapshot(guide)["rules"]]
    assert [(rule.id, rule.title) for rule in guide_rules(guide)] == published


@pytest.mark.parametrize("guide", GUIDES)
def test_every_checked_rule_has_a_case(guide: Guide) -> None:
    text: str = "\n".join(file.read_text(encoding="utf-8") for file in (HERE / "cases" / guide).rglob("*") if file.is_file())
    proven: set[str] = set(
        re.findall(r"\b[A-Z]+\d{3}\b", "\n".join(re.findall(r"(?:expect: |^\S+:\d+: ).*", text, re.MULTILINE)))
    )
    claimed: set[str] = {rule.id for rule in guide_rules(guide) if rule.is_checked_here}
    prefix: str = re.sub(r"\d", "", guide_rules(guide)[0].id)
    assert {rule for rule in proven if re.sub(r"\d", "", rule) == prefix} == claimed


def example_findings(example: dict[str, str], root: Path) -> list[str]:
    copytree(HERE / "baseline", root)
    path: Path = root / FILE_NAMES[example["language"]]
    if example["language"] in ("c", "cpp") and re.match(r"\s*#ifndef", example["code"]):
        path = path.with_suffix(".h" if example["language"] == "c" else ".hpp")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(example["code"], encoding="utf-8", newline="\n")
    report: Report = check_path(root, [path.relative_to(root).as_posix()])
    ignored: frozenset[str] = FRAGMENT_RULES.get(example["language"], frozenset())
    return [str(finding) for finding in report.findings if finding.rule not in ignored]


@pytest.mark.parametrize("guide", GUIDES)
def test_guide_examples_pass(guide: Guide, tmp_path: Path) -> None:
    problems: dict[str, list[str]] = {}
    for number, example in enumerate(snapshot(guide)["examples"]):
        found: list[str] = example_findings(example, tmp_path / str(number))
        if example["kind"] == "do" and found:
            problems[f"{number} {example['rule']}"] = found
    assert problems == {}


@pytest.mark.parametrize("guide", GUIDES)
def test_avoid_examples_fail_their_own_rule(guide: Guide, tmp_path: Path) -> None:
    checked: set[str] = {rule.id for rule in guide_rules(guide) if rule.is_checked_here}
    missed: list[str] = []
    for number, example in enumerate(snapshot(guide)["examples"]):
        if example["kind"] != "avoid" or example["rule"] not in checked:
            continue
        if not any(f": {example['rule']}: " in line for line in example_findings(example, tmp_path / str(number))):
            missed.append(f"{number} {example['rule']}")
    assert missed == []
