"""Runs every check that applies and collects one report."""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Final

from ._allow import RULE as ALLOW_RULE
from ._allow import Allowance, apply_allowances, read_allowances
from ._c import is_cpp_header
from ._model import GRAMMARS, GUIDES, Finding, Guide, Source, line_of
from ._project import Project, changed_lines, find_settings, load_project
from ._registry import CHECKS, FACTS, PROJECT_CHECKS

_PREFIXES: Final[dict[str, Guide]] = {
    "D": "typescript",
    "RX": "react-typescript",
    "JS": "javascript",
    "PY": "python",
    "RS": "rust",
    "K": "kotlin",
    "SW": "swift-swiftui",
    "DF": "dart-flutter",
    "G": "godot",
    "C": "c",
    "CPP": "cpp",
}
_SUFFIX_GUIDES: Final[dict[str, tuple[Guide, ...]]] = {
    ".ts": ("typescript",),
    ".mts": ("typescript",),
    ".cts": ("typescript",),
    ".tsx": ("typescript", "react-typescript"),
    ".js": ("javascript",),
    ".mjs": ("javascript",),
    ".cjs": ("javascript",),
    ".jsx": ("javascript", "react-typescript"),
    ".py": ("python",),
    ".rs": ("rust",),
    ".kt": ("kotlin",),
    ".kts": ("kotlin",),
    ".swift": ("swift-swiftui",),
    ".dart": ("dart-flutter",),
    ".gd": ("godot",),
    ".c": ("c",),
    ".h": ("c",),
    ".inl": ("c",),
    ".cpp": ("cpp",),
    ".cc": ("cpp",),
    ".cxx": ("cpp",),
    ".hpp": ("cpp",),
    ".hh": ("cpp",),
}
_LEVEL_LIMIT: Final[dict[str, int]] = {"types": 2, "form": 6, "max": 999}


@dataclass(frozen=True)
class RuleEntry:
    """One guide rule and the sentence that says how it is checked."""

    id: str
    title: str
    checked_by: str

    @property
    def is_checked_here(self) -> bool:
        return "the style checker" in self.checked_by

    @property
    def is_reviewed(self) -> bool:
        return "review" in self.checked_by


@dataclass(frozen=True)
class Report:
    """The result of one run. Only `findings` decide whether it passed."""

    findings: tuple[Finding, ...]
    reviews: tuple[Finding, ...]
    unread: tuple[Finding, ...]
    checked: int
    guides: tuple[Guide, ...]
    skipped: int = 0

    @property
    def is_clean(self) -> bool:
        return not self.findings


@cache
def guide_rules(guide: Guide) -> tuple[RuleEntry, ...]:
    """Every rule of a guide, in order."""
    text: str = resources.files(__package__).joinpath("rules").joinpath(f"{guide}.json").read_text(encoding="utf-8")
    entries: list[dict[str, str]] = json.loads(text)  # style-allow: PY011 the package ships this file and a test checks its shape
    return tuple(RuleEntry(entry["id"], entry["title"], entry["checked_by"]) for entry in entries)


def guide_of(rule: str) -> Guide | None:
    """The guide a rule number belongs to."""
    prefix: str = re.sub(r"\d+$", "", rule)
    return _PREFIXES.get(prefix)


def _applies(rule: str, project: Project) -> bool:
    guide: Guide | None = guide_of(rule)
    if guide is None:
        return True
    if guide not in project.settings.guides or rule in project.settings.rules_off:
        return False
    if guide in ("c", "cpp"):
        return int(re.sub(r"\D", "", rule)) <= _LEVEL_LIMIT[project.settings.c_level]
    return True


def _unread_parts(source: Source) -> list[Finding]:
    """Places the parser could not follow, where a check may have missed something."""
    if source.suffix == ".py":
        try:
            ast.parse(source.text)
        except SyntaxError as error:
            version: str = f"{sys.version_info.major}.{sys.version_info.minor}"
            return [
                Finding(
                    source.path,
                    error.lineno or 1,
                    "unread",
                    f"Python {version} cannot parse this file, so only its name was checked",
                )
            ]
        return []
    # A C++ header named .h has one finding that says so; its body is not C.
    if source.suffix not in GRAMMARS or (source.suffix == ".h" and is_cpp_header(source)):
        return []
    # Two grammars step over a symbol they do not know: the colon of C23's `enum : u8`, the arrow of a Kotlin receiver type.
    lines: list[int] = sorted({line_of(node) for node in source.nodes("ERROR") if node.text() not in (":", "->")})
    if not lines:
        return []
    return [Finding(source.path, lines[0], "unread", f"the parser could not follow {len(lines)} place(s) from this line on")]


def check_project(project: Project, only: Set[str] | None = None) -> Report:
    """Run every check on a loaded project, or only on some of its files. The other files still supply names and settings."""
    project.collectors = FACTS
    found: list[Finding] = []
    unread: list[Finding] = []
    allowances: list[Allowance] = []
    checked: list[Source] = [source for source in project.sources if only is None or source.path in only]
    for source in checked:
        for check in CHECKS.get(source.suffix, ()):
            found.extend(Finding(source.path, hit.line, hit.rule, hit.message, hit.is_review) for hit in check(source, project))
        unread.extend(_unread_parts(source))
        allowed, problems = read_allowances(source)
        allowances.extend(allowed)
        found.extend(problems)
    for project_check in PROJECT_CHECKS:
        found.extend(finding for finding in project_check(project) if project.covers(finding.path))
    active: list[Finding] = [finding for finding in dict.fromkeys(found) if _applies(finding.rule, project)]
    kept: list[Finding] = apply_allowances(active, allowances)
    kept.extend(
        Finding(allowance.path, allowance.line, ALLOW_RULE, f"nothing here breaks {allowance.rule}; remove the allowance")
        for allowance in allowances
        if not allowance.is_used and _applies(allowance.rule, project)
    )
    kept.sort(key=lambda finding: (finding.path, finding.line, finding.rule, finding.message))
    seen: set[Guide] = {guide for source in checked for guide in _SUFFIX_GUIDES.get(source.suffix, ())}
    return Report(
        findings=tuple(finding for finding in kept if not finding.is_review),
        reviews=tuple(finding for finding in kept if finding.is_review),
        unread=tuple(unread),
        checked=len(checked),
        guides=tuple(guide for guide in GUIDES if guide in seen and guide in project.settings.guides),
        skipped=project.skipped,
    )


def _on_changed_lines(findings: Sequence[Finding], changed: Mapping[str, set[int]], sources: set[str]) -> tuple[Finding, ...]:
    """Findings on changed lines. A finding in a configuration file counts when the file changed at all."""
    return tuple(
        finding
        for finding in findings
        if finding.path in changed and (finding.line in changed[finding.path] or finding.path not in sources)
    )


def check_path(root: Path, paths: Sequence[str] = (), changed_since: str | None = None) -> Report:
    """Check a folder with its own settings, or only the lines changed since a commit."""
    project: Project = load_project(root, paths, find_settings(root))
    if changed_since is None:
        return check_project(project)
    changed: dict[str, set[int]] = changed_lines(root, changed_since)
    report: Report = check_project(project, only=changed.keys())
    sources: set[str] = {source.path for source in project.sources}
    return Report(
        findings=_on_changed_lines(report.findings, changed, sources),
        reviews=_on_changed_lines(report.reviews, changed, sources),
        unread=tuple(finding for finding in report.unread if finding.path in changed),
        checked=len(sources.intersection(changed)),
        guides=report.guides,
        skipped=report.skipped,
    )
