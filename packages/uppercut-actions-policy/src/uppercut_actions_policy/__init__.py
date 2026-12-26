"""Checks GitHub Actions workflow files against a written policy."""

from __future__ import annotations

from typing import Final

from .policy import RULES, Finding, Visibility, check_workflow

__all__: Final[tuple[str, ...]] = ("RULES", "Finding", "Visibility", "check_workflow")
