"""What a run found."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Finding:
    """One thing that is wrong, in one file."""

    rule: str
    file: Path
    message: str


@dataclass(frozen=True)
class Report:
    """The skills that were read and everything wrong with them."""

    skills: tuple[Path, ...]
    findings: tuple[Finding, ...]
    empty: tuple[Path, ...] = ()
    """The paths that were given and hold no skill."""

    @property
    def is_clean(self) -> bool:
        """Whether skills were read under every path and nothing was wrong. No skill at all is not clean."""
        return bool(self.skills) and not self.empty and not self.findings
