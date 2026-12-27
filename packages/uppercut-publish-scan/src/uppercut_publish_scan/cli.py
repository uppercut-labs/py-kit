"""The publish-scan command."""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .gitleaks import GitleaksError, find_gitleaks, scan_commits, scan_files, scan_packed
from .gitrepo import GitError, Repository
from .rules import PRESETS, Allowance, Preset, Rule, RulesError, RuleSet, read_allowances, read_values, read_words
from .scanner import ALL_REFS, CutOffError, NothingExaminedError, Report, Scanner

WORDS_VARIABLE: Final[str] = "PUBLISH_SCAN_WORDS"
EMAILS_VARIABLE: Final[str] = "PUBLISH_SCAN_ALLOWED_EMAILS"
SHOWN_FINDINGS: Final[int] = 200

EPILOG: Final[str] = f"""\
Presets:
{chr(10).join(f"  {name:14} {preset.summary}" for name, preset in PRESETS.items())}

Word list: one regular expression on each line, in any case. A line may also be word:TERM (a whole word), text:TERM
(exactly this text) or allow:EXPRESSION (fine, although a word is in it). Lines that start with # are skipped.
The list is private: keep it outside the repository. Nothing prints it, only the number of the line that matched.

Exit code 0 is clean, 1 means something was found, 2 means the scan could not run or there was nothing to examine.
"""


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    tree: list[Path] = field(default_factory=list)
    folder: list[Path] = field(default_factory=list)
    staged: bool = False
    range: list[str] = field(default_factory=list)
    history: bool = False
    message: Path | None = None
    archive: list[Path] = field(default_factory=list)
    file: list[Path] = field(default_factory=list)
    repo: Path = Path()
    preset: list[str] = field(default_factory=list)
    words: Path | None = None
    values_from: list[Path] = field(default_factory=list)
    public_value: list[str] = field(default_factory=list)
    forbid: list[str] = field(default_factory=list)
    forbid_file: list[str] = field(default_factory=list)
    require: list[str] = field(default_factory=list)
    allow_email: list[str] = field(default_factory=list)
    commit_email: list[str] = field(default_factory=list)
    allow: Path | None = None
    skip: list[str] = field(default_factory=list)
    allow_empty: bool = False
    gitleaks: str | None = None
    json: bool = False


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="publish-scan",
        description="Look for text that must not leave. Fails when it finds some, and when it examined nothing.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    targets: argparse._ArgumentGroup = parser.add_argument_group("what to look at (any of these together; the default is --tree .)")
    targets.add_argument(
        "--tree", action="append", nargs="?", const=Path(), type=Path, metavar="DIR", help="files git would publish: tracked, or new and not ignored"
    )
    targets.add_argument("--folder", action="append", type=Path, metavar="DIR", help="every file in a folder, ignored by git or not, such as a finished build")
    targets.add_argument("--staged", action="store_true", help="files the next commit adds or changes, as staged")
    targets.add_argument("--range", action="append", metavar="A..B", help="files and messages of the commits git rev-list names, such as origin/main..HEAD")
    targets.add_argument("--history", action="store_true", help="every commit, message, branch and tag")
    targets.add_argument("--message", type=Path, metavar="FILE", help="one commit message, from a commit-msg hook")
    targets.add_argument("--archive", action="append", type=Path, metavar="FILE", help="a .tgz, .whl, .tar.gz, .nupkg, .zip or other packed file")
    targets.add_argument("--file", action="append", type=Path, metavar="FILE", help="one file that is released as it is, such as a script")
    targets.add_argument("--repo", type=Path, metavar="DIR", help="the repository for --staged, --range, --history and --message (default .)")
    rules: argparse._ArgumentGroup = parser.add_argument_group("what to look for")
    rules.add_argument("--preset", action="append", choices=tuple(PRESETS), help="a ready group of rules; repeat it for more")
    rules.add_argument("--words", type=Path, metavar="FILE", help=f"the private word list (default ${WORDS_VARIABLE})")
    rules.add_argument("--values-from", action="append", type=Path, metavar="ENV", help="every value of this env file; only its name is printed")
    rules.add_argument("--public-value", action="append", metavar="NAME", help="a name in that env file whose value is no secret")
    rules.add_argument("--forbid", action="append", metavar="TEXT", help="this exact text, which is printed when found")
    rules.add_argument("--forbid-file", action="append", metavar="GLOB", help="files that must not be there, such as '*.map'")
    rules.add_argument("--require", action="append", metavar="GLOB", help="a file that must be there, such as LICENSE")
    rules.add_argument("--gitleaks", nargs="?", const="gitleaks", metavar="PATH", help="also run gitleaks over the trees, folders, commits, archives and files")
    fine: argparse._ArgumentGroup = parser.add_argument_group("what is fine")
    fine.add_argument(
        "--allow-email", action="append", metavar="ADDRESS", help=f"an address that may appear; every commit must then use one (also ${EMAILS_VARIABLE})"
    )
    fine.add_argument(
        "--commit-email", action="append", metavar="ADDRESS", help="an address commits may use; every commit must use one, and files are still searched for it"
    )
    fine.add_argument("--allow", type=Path, metavar="FILE", help="lines of `<rule or *> <glob>  # reason` for findings that are fine")
    fine.add_argument("--skip", action="append", metavar="GLOB", help="files not to look at; the summary counts them")
    fine.add_argument("--allow-empty", action="store_true", help="let a target with nothing in it pass, for commit hooks")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    return parser


def _parse(argv: Sequence[str] | None) -> Options:
    given: argparse.Namespace = _parser().parse_args(argv)
    return Options(**{name: value for name, value in vars(given).items() if value is not None})


def _split(values: Sequence[str]) -> list[str]:
    return [part.strip() for value in values for part in value.split(",") if part.strip()]


@dataclass(frozen=True)
class Plan:
    """The rules of a run and what goes with them."""

    rules: RuleSet
    words_file: Path | None
    allow: tuple[Allowance, ...]
    require: tuple[str, ...]
    notes: tuple[str, ...]


def _without_gitleaks(options: Options) -> list[str]:
    """The targets given that gitleaks does not read."""
    given: tuple[tuple[str, bool], ...] = (("--staged", options.staged), ("--message", options.message is not None))
    return [name for name, is_given in given if is_given]


def _plan(options: Options, environment: dict[str, str]) -> Plan:
    presets: list[Preset] = [PRESETS[name] for name in options.preset]
    rules: list[Rule] = list(dict.fromkeys(rule for preset in presets for rule in preset.rules))
    allowed: list[re.Pattern[str]] = []
    notes: list[str] = []
    words_file: Path | None = options.words or (Path(environment[WORDS_VARIABLE]) if environment.get(WORDS_VARIABLE) else None)
    if words_file is not None:
        words: list[Rule]
        words, allowed = read_words(words_file)
        rules += words
    for env_file in options.values_from:
        found: list[Rule]
        too_short: list[str]
        found, too_short = read_values(env_file, options.public_value)
        rules += found
        if too_short:
            notes.append(f"too short to look for in {env_file}: {', '.join(too_short)}")
    rules += [Rule("forbidden-text", f'contains "{text}"', re.compile(re.escape(text)), (text.lower(),)) for text in options.forbid if text]
    if not rules and not options.forbid_file and options.gitleaks is None:
        raise RulesError("nothing to look for: give a --preset, --words, --values-from, --forbid, --forbid-file or --gitleaks")
    unseen: list[str] = _without_gitleaks(options) if options.gitleaks is not None else []
    if unseen and not rules and not options.forbid_file:
        raise RulesError(f"nothing to look for in {', '.join(unseen)}: gitleaks does not read them, so give a --preset or --words too")
    if unseen:
        notes.append(f"gitleaks did not look at {', '.join(unseen)}")
    emails: list[str] = _split([*options.allow_email, environment.get(EMAILS_VARIABLE, "")])
    return Plan(
        RuleSet(rules, allowed, emails, any(preset.secret_files for preset in presets), options.forbid_file, options.commit_email),
        words_file,
        tuple(read_allowances(options.allow)) if options.allow else (),
        (*options.require, *(glob for preset in presets for glob in preset.require)),
        tuple(notes),
    )


def _revisions(text: str) -> list[str]:
    parts: list[str] = text.split()
    if not parts or any(part.startswith("-") for part in parts):
        raise GitError("--range takes revisions such as origin/main..HEAD, not options")
    return parts


def run(options: Options, environment: dict[str, str]) -> Report:
    """Scan everything the options name."""
    program: str | None = find_gitleaks(options.gitleaks) if options.gitleaks is not None else None
    plan: Plan = _plan(options, environment)
    scanner: Scanner = Scanner(
        plan.rules, allow=plan.allow, skip=options.skip, require=plan.require, words_file=plan.words_file, allow_empty=options.allow_empty
    )
    repository: Repository = Repository(options.repo)
    ranges: list[list[str]] = [_revisions(text) for text in options.range]
    default: bool = not (options.folder or options.staged or ranges or options.history or options.message or options.archive or options.file)
    for folder in options.tree or ([Path()] if default else []):
        published: list[Path] = scanner.tree(folder)
        if program is not None:
            scanner.add(scan_files(program, folder, published))
    for folder in options.folder:
        everything: list[Path] = scanner.folder(folder)
        if program is not None:
            scanner.add(scan_files(program, folder, everything))
    if options.staged:
        scanner.staged(repository)
    for revisions in ranges:
        scanner.commits(repository, revisions)
        if program is not None:
            scanner.add(scan_commits(program, options.repo, revisions))
    if options.history:
        scanner.history(repository)
        if program is not None:
            scanner.add(scan_commits(program, options.repo, ALL_REFS))
    if options.message is not None:
        scanner.message(repository, options.message)
    for archive in options.archive:
        scanner.archive(archive)
    for file in options.file:
        scanner.file(file)
    if program is not None:
        for packed in (*options.archive, *options.file):
            scanner.add(scan_packed(program, packed))
    report: Report = scanner.report()
    report.notes += plan.notes
    return report


def _summary(report: Report) -> str:
    counts: list[tuple[int, str, str]] = [
        (report.files, "file", ""),
        (report.packed_files, "file", " inside archives"),
        (report.commits, "commit", ""),
        (report.messages, "message", ""),
    ]
    looked: str = ", ".join(f"{count} {noun}{'' if count == 1 else 's'}{where}" for count, noun, where in counts if count)
    if not looked:
        return "publish-scan: there was nothing to look at, and --allow-empty lets that pass"
    extra: list[str] = [f"{count} {name}" for count, name in ((report.skipped, "skipped"), (report.allowed, "allowed")) if count]
    result: str = "clean" if report.ok else f"{len(report.findings)} found"
    return f"publish-scan: {result} (looked at {looked}{'; ' if extra else ''}{', '.join(extra)})"


def _print(report: Report, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"ok": report.ok, **dataclasses.asdict(report)}, indent=2))
        return
    for finding in report.findings[:SHOWN_FINDINGS]:
        print(finding)
    if len(report.findings) > SHOWN_FINDINGS:
        print(f"and {len(report.findings) - SHOWN_FINDINGS} more; --json prints them all")
    for note in report.notes:
        print(f"note: {note}")
    print(_summary(report))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    options: Options = _parse(argv)
    try:
        report: Report = run(options, dict(os.environ))
    except (RulesError, GitError, GitleaksError, NothingExaminedError, CutOffError, OSError) as error:
        print(f"publish-scan: {error}", file=sys.stderr)
        return 2
    _print(report, options.json)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
