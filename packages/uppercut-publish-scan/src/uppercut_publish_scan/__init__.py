"""Look for text that must not leave in a tree, staged changes, commits, a commit message, a built bundle or an archive."""

from .cli import Options, run
from .gitleaks import GitleaksError
from .gitrepo import GitError, Repository
from .rules import MIN_VALUE_LENGTH, PRESETS, Allowance, Preset, Rule, RulesError, RuleSet, read_allowances, read_values, read_words
from .scanner import CutOffError, Finding, NothingExaminedError, Report, Scanner

__all__ = [
    "MIN_VALUE_LENGTH",
    "PRESETS",
    "Allowance",
    "CutOffError",
    "Finding",
    "GitError",
    "GitleaksError",
    "NothingExaminedError",
    "Options",
    "Preset",
    "Report",
    "Repository",
    "Rule",
    "RuleSet",
    "RulesError",
    "Scanner",
    "read_allowances",
    "read_values",
    "read_words",
    "run",
]
