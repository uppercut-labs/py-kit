"""Checks source code against the Uppercut style guides."""

from __future__ import annotations

from ._model import GUIDES, Finding, Guide
from ._project import Settings, StyleCheckError, find_settings
from ._run import Report, RuleEntry, check_path, guide_rules

__all__ = [
    "GUIDES",
    "Finding",
    "Guide",
    "Report",
    "RuleEntry",
    "Settings",
    "StyleCheckError",
    "check_path",
    "find_settings",
    "guide_rules",
]
