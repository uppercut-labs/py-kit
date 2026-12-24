"""Command line: one line per finding, then the places a person reads, then a summary."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from io import TextIOWrapper
from pathlib import Path

from ._model import GUIDES, Finding, Guide
from ._project import StyleCheckError
from ._run import Report, RuleEntry, check_path, guide_of, guide_rules


def build_parser() -> argparse.ArgumentParser:
    """The options, with help a coding agent can act on."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="uppercut-style-check",
        description="Check source code against the Uppercut style guides.",
        epilog="Exit code 0 is clean, 1 means findings, 2 means it could not run.",
    )
    parser.add_argument(
        "paths", nargs="*", metavar="PATH", help="files or folders under the root (default: everything git knows)"
    )
    parser.add_argument("--root", type=Path, help="the project folder (default: the git top level of the current folder)")
    parser.add_argument(
        "--changed", nargs="?", const="HEAD", metavar="COMMIT", help="report only lines changed since a commit (default HEAD)"
    )
    parser.add_argument("--rule", action="append", default=[], metavar="ID", help="report only this rule; repeat it for more")
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        metavar="N",
        help="print at most N lines for each rule, and count the rest (default 20; 0 prints all)",
    )
    parser.add_argument("--json", action="store_true", dest="is_json", help="print one JSON object with everything")
    parser.add_argument(
        "--rules", nargs="*", metavar="GUIDE", help="print every rule and how it is checked, for these guides or for all of them"
    )
    return parser


def _git_top_level() -> Path:
    done: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False, encoding="utf-8"
    )
    return Path(done.stdout.strip()) if done.returncode == 0 else Path.cwd()


def _as_record(finding: Finding) -> dict[str, str | int]:
    return {"path": finding.path, "line": finding.line, "rule": finding.rule, "message": finding.message}


def _print_rules(names: Sequence[str], *, is_json: bool) -> None:
    unknown: list[str] = [name for name in names if name not in GUIDES]
    if unknown:
        raise StyleCheckError(f"unknown guide {unknown[0]!r}; use one of {', '.join(GUIDES)}")
    guides: tuple[Guide, ...] = tuple(guide for guide in GUIDES if not names or guide in names)
    if is_json:
        table: dict[str, list[dict[str, str]]] = {
            guide: [{"id": rule.id, "title": rule.title, "checked_by": rule.checked_by} for rule in guide_rules(guide)]
            for guide in guides
        }
        print(json.dumps(table, indent=2, ensure_ascii=False))
        return
    for guide in guides:
        print(guide)
        for rule in guide_rules(guide):
            print(f"  {rule.id}  {rule.title}. Checked by {rule.checked_by}.")


def _review_rules(report: Report) -> list[RuleEntry]:
    return [rule for guide in report.guides for rule in guide_rules(guide) if rule.is_reviewed]


def _print_findings(findings: Sequence[Finding], limit: int, indent: str = "") -> None:
    """Findings grouped by rule, the most frequent first, with the ones past the limit counted."""
    by_rule: dict[str, list[Finding]] = {}
    for finding in findings:
        by_rule.setdefault(finding.rule, []).append(finding)
    for rule, group in sorted(by_rule.items(), key=lambda item: (-len(item[1]), item[0])):
        shown: list[Finding] = group if limit <= 0 else group[:limit]
        for finding in shown:
            print(f"{indent}{finding}")
        if len(group) > len(shown):
            print(f"{indent}{rule}: {len(group) - len(shown)} more; see them all with --rule {rule} --limit 0")


def _only(report: Report, rules: Sequence[str]) -> Report:
    """The report for some rules, or all of it when none are named."""
    if not rules:
        return report
    for rule in rules:
        if guide_of(rule) is None:
            raise StyleCheckError(f"unknown rule {rule!r}")
    return replace(
        report,
        findings=tuple(finding for finding in report.findings if finding.rule in rules),
        reviews=tuple(finding for finding in report.reviews if finding.rule in rules),
    )


def _print_report(report: Report, *, is_json: bool, limit: int) -> None:
    if is_json:
        print(
            json.dumps(
                {
                    "ok": report.is_clean,
                    "checked": report.checked,
                    "skipped": report.skipped,
                    "guides": list(report.guides),
                    "findings": [_as_record(finding) for finding in report.findings],
                    "read": [_as_record(finding) for finding in report.reviews],
                    "unread": [_as_record(finding) for finding in report.unread],
                    "review_rules": [{"id": rule.id, "title": rule.title} for rule in _review_rules(report)],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    _print_findings(report.findings, limit)
    if report.reviews:
        print("\nPlaces to read. The rule needs a person's or an agent's judgment, so these never fail the run:")
        _print_findings(report.reviews, limit, indent="  ")
    if report.unread:
        print("\nPlaces the parser could not follow, so a check may have missed something:")
        for finding in report.unread:
            print(f"  {finding.path}:{finding.line}: {finding.message}")
    counts: str = ", ".join(
        f"{rule} {count}" for rule, count in Counter(finding.rule for finding in report.findings).most_common()
    )
    print(
        f"\nChecked {report.checked} files against {', '.join(report.guides) or 'no guide'}: "
        f"{len(report.findings)} findings{f' ({counts})' if counts else ''}, {len(report.reviews)} places to read, "
        f"{len(_review_rules(report))} rules left to review (--rules lists them)."
    )
    if report.skipped:
        print(f"Left out {report.skipped} generated or minified files.")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    options: argparse.Namespace = build_parser().parse_args(argv)
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if options.rules is not None:
            _print_rules(options.rules, is_json=options.is_json)
            return 0
        root: Path = (options.root or _git_top_level()).resolve()
        report: Report = _only(check_path(root, options.paths, options.changed), options.rule)
    except (StyleCheckError, OSError) as error:
        print(f"uppercut-style-check: {error}", file=sys.stderr)
        return 2
    _print_report(report, is_json=options.is_json, limit=options.limit)
    if report.checked == 0 and options.changed is None:
        print("uppercut-style-check: no source files to check", file=sys.stderr)
        return 2
    return 0 if report.is_clean else 1
