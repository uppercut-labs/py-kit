"""Check folders of agent skills: front matter, limits, references, and whether the model may use them."""

from __future__ import annotations

from .checks import Settings, check_skill, lint
from .frontmatter import Document, FrontMatterError, read_document, read_mapping
from .invocability import hidden_settings
from .report import Finding, Report
from .skills import SkillFolder, find_skills

__all__ = [
    "Document",
    "Finding",
    "FrontMatterError",
    "Report",
    "Settings",
    "SkillFolder",
    "check_skill",
    "find_skills",
    "hidden_settings",
    "lint",
    "read_document",
    "read_mapping",
]
