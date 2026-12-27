"""What is checked in one skill, and across all of them."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeAlias

from .frontmatter import Document, FrontMatterError, read_document, read_mapping
from .invocability import hidden_settings
from .plugins import check_plugins
from .references import linked_paths, named_paths
from .report import Finding, Report
from .skills import ENTRY_NAME, SkillFolder, find_skills, is_allowed, is_skipped, walk_files

NAME_LIMIT: Final[int] = 64
DESCRIPTION_LIMIT: Final[int] = 1024
LISTING_LIMIT: Final[int] = 1536
"""Claude Code cuts `description` and `when_to_use` together after this many characters."""
COMPATIBILITY_LIMIT: Final[int] = 500
MAX_LINES: Final[int] = 500
OPENAI_SETTINGS: Final[str] = "agents/openai.yaml"

_NAME: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TAG: Final[re.Pattern[str]] = re.compile(r"</?[A-Za-z][^>]*>")


@dataclass(frozen=True)
class Settings:
    """What to hold the skills to."""

    max_lines: int = MAX_LINES
    is_openai_required: bool = False
    """Whether every skill needs an `agents/openai.yaml`."""
    skip: tuple[str, ...] = ()
    """Paths to leave out, from the folder being checked. `*` matches `/` too."""
    allow: tuple[str, ...] = ()
    """Findings that are fine, as `rule:path`."""


Problem: TypeAlias = tuple[str, str]
"""A rule and what is wrong."""


def _text(fields: Mapping[str, object], name: str) -> str | None:
    value: object = fields.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _name_problems(fields: Mapping[str, object], folder: Path) -> Iterator[Problem]:
    name: str | None = _text(fields, "name")
    if name is None:
        yield "name", "there is no name (a text)"
        return
    # A repository that is one skill sits in whatever folder somebody cloned it to.
    if name != folder.name and not (folder / ".git").exists():
        yield "name", f'the name is "{name}" and the folder is "{folder.name}"'
    if len(name) > NAME_LIMIT:
        yield "name", f"the name has {len(name)} characters; {NAME_LIMIT} is the most"
    if not _NAME.fullmatch(name):
        yield "name", f'"{name}" may only have small letters, digits and single hyphens between them'


def _description_problems(fields: Mapping[str, object]) -> Iterator[Problem]:
    description: str | None = _text(fields, "description")
    if description is None:
        yield "description", "there is no description (a text), so nothing tells the model when to use it"
        return
    if len(description) > DESCRIPTION_LIMIT:
        yield "description", f"the description has {len(description)} characters; {DESCRIPTION_LIMIT} is the most"
    when: object = fields.get("when_to_use")
    listed: int = len(description) + (len(when.strip()) if isinstance(when, str) else 0)
    if len(description) <= DESCRIPTION_LIMIT and listed > LISTING_LIMIT:
        yield "description", f"description and when_to_use have {listed} characters; they are cut after {LISTING_LIMIT}"
    tag: re.Match[str] | None = _TAG.search(description)
    if tag is not None:
        yield "description", f"the description holds the tag {tag.group()}, which some hosts refuse"


def _entry_problems(document: Document, text: str, folder: Path, settings: Settings) -> Iterator[Problem]:
    yield from _name_problems(document.fields, folder)
    yield from _description_problems(document.fields)
    compatibility: object = document.fields.get("compatibility")
    if compatibility is not None and (not isinstance(compatibility, str) or len(compatibility) > COMPATIBILITY_LIMIT):
        yield "compatibility", f"compatibility must be a text of at most {COMPATIBILITY_LIMIT} characters"
    lines: int = len(text.splitlines())
    if lines >= settings.max_lines:
        yield "length", f"{lines} lines; from {settings.max_lines} on, move detail to files in references/"
    if not document.body.strip():
        yield "body", "there are no instructions below the front matter"
    for setting in hidden_settings(document.fields):
        yield "hidden-from-model", f"{setting} keeps the model from using this skill by itself"


def _is_sibling_entry(path: Path, skill: Path) -> bool:
    """Whether a link points at the skill next door as a whole, which is installed beside this one."""
    return path.name == ENTRY_NAME and path.parent.parent == skill.parent


def _existing(path: Path) -> Path | None:
    """The file or folder that a link leads to. A target that no file can have as its name leads nowhere."""
    try:
        return path.resolve(strict=True)
    except (OSError, ValueError):
        return None


def _reference_problems(file: Path, markdown: str, skill: Path) -> Iterator[Problem]:
    for target in linked_paths(markdown):
        path: Path | None = _existing(file.parent / target)
        if path is None:
            yield "dead-reference", f"it links to {target}, which does not exist"
        elif not path.is_relative_to(skill) and not _is_sibling_entry(path, skill):
            yield "leaves-skill", f"it links to {target}, outside the skill, so the link is dead where the skill is installed alone"
    if file.parent == skill:
        for target in named_paths(markdown):
            # Without a folder of that name the text is about another project's files.
            if (skill / target.split("/", 1)[0]).is_dir() and not (skill / target).exists():
                yield "dead-reference", f"it names {target}, which does not exist"


def _openai_problems(skill: Path, name: str, is_required: bool) -> Iterator[Problem]:
    path: Path = skill / OPENAI_SETTINGS
    if not path.is_file():
        if is_required:
            yield "openai", "the file does not exist"
        return
    try:
        fields: dict[str, object] = read_mapping(path.read_text(encoding="utf-8"))
    except (FrontMatterError, UnicodeDecodeError) as error:
        yield "openai", str(error)
        return
    for setting in hidden_settings(fields):
        yield "hidden-from-model", f"{setting} keeps the model from using this skill by itself"
    interface: object = fields.get("interface")
    values: Mapping[object, object] = interface if isinstance(interface, dict) else {}
    if is_required:
        for key in ("display_name", "short_description", "default_prompt"):
            if not isinstance(values.get(key), str):
                yield "openai", f"interface.{key} is missing"
    prompt: object = values.get("default_prompt")
    if isinstance(prompt, str) and not re.search(rf"\$(?:[a-z0-9-]+:)?{re.escape(name)}(?![a-z0-9-])", prompt):
        yield "openai", f"interface.default_prompt does not mention ${name}"
    for key in ("icon_small", "icon_large"):
        icon: object = values.get(key)
        if isinstance(icon, str) and not (skill / icon).is_file():
            yield "dead-reference", f"interface.{key} names {icon}, which does not exist"


def check_skill(skill: SkillFolder, settings: Settings | None = None) -> tuple[Finding, ...]:
    """Everything wrong with one skill's own files."""
    wanted: Settings = settings or Settings()
    entry: Path = skill.entry
    found: list[Finding] = []
    try:
        text: str = entry.read_text(encoding="utf-8")
        document: Document = read_document(text)
    except UnicodeDecodeError:
        return (Finding("front-matter", entry, "the file is not UTF-8 text"),)
    except FrontMatterError as error:
        return (Finding("front-matter", entry, str(error)),)
    found.extend(Finding(rule, entry, message) for rule, message in _entry_problems(document, text, skill.path, wanted))
    openai: Path = skill.path / OPENAI_SETTINGS
    found.extend(
        Finding(rule, openai, message) for rule, message in _openai_problems(skill.path, skill.path.name, wanted.is_openai_required)
    )
    for file in walk_files(skill.path):
        if file.suffix.lower() == ".md" and not is_skipped(file, skill.root, wanted.skip):
            markdown: str = document.body if file == entry else file.read_text(encoding="utf-8", errors="replace")
            found.extend(Finding(rule, file, message) for rule, message in _reference_problems(file, markdown, skill.path))
    return tuple(found)


def _nested(skills: Sequence[SkillFolder]) -> Iterator[Finding]:
    folders: frozenset[Path] = frozenset(skill.path for skill in skills)
    for skill in skills:
        outer: Path | None = next((parent for parent in skill.path.parents if parent in folders), None)
        if outer is not None:
            yield Finding("nested-skill", skill.entry, f"it is inside the skill {outer.name}; make it a file in its references/")


def lint(paths: Sequence[Path], settings: Settings | None = None) -> Report:
    """Check every skill under some folders, and the plugin manifests that list them."""
    wanted: Settings = settings or Settings()
    skills: dict[Path, SkillFolder] = {}
    findings: list[Finding] = []
    empty: list[Path] = []
    for path in paths:
        below: tuple[SkillFolder, ...] = find_skills(path, wanted.skip)
        if not below:
            empty.append(path)
        for skill in below:
            skills.setdefault(skill.path, skill)
    for skill in skills.values():
        findings.extend(check_skill(skill, wanted))
    findings.extend(_nested(tuple(skills.values())))
    roots: tuple[Path, ...] = tuple(dict.fromkeys(path.resolve() for path in paths))
    for root in roots:
        findings.extend(check_plugins(root, tuple(skills), wanted.skip))
    kept: list[Finding] = [one for one in dict.fromkeys(findings) if not is_allowed(one.rule, one.file, roots, wanted.allow)]
    return Report(skills=tuple(skills), findings=tuple(kept), empty=tuple(empty))
