from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

SOURCE: Final[Path] = Path(__file__).resolve().parents[1] / "src"
BODY: Final[str] = "\n# Steps\n\nDo it.\n"


def entry(name: str, extra: str = "", *, description: str = "Rename files. Use when names clash.", body: str = BODY) -> str:
    """A SKILL.md with nothing wrong, plus some front matter lines."""
    return f"---\nname: {name}\ndescription: {description}\n{extra}---\n{body}"


@dataclass(frozen=True)
class Outcome:
    """What one run of the command did."""

    code: int
    out: str
    err: str

    @property
    def findings(self) -> list[str]:
        """The lines above the summary."""
        return self.out.splitlines()[:-1]


class Project:
    """A folder of skills, checked with the real command."""

    def __init__(self, folder: Path) -> None:
        self.folder: Final[Path] = folder

    def write(self, files: Mapping[str, str]) -> Project:
        for name, text in files.items():
            path: Path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        return self

    def lint(self, *arguments: str, encoding: str = "utf-8") -> Outcome:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-m", "uppercut_skill_lint", *arguments],
            cwd=self.folder,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env={**os.environ, "PYTHONPATH": str(SOURCE), "PYTHONIOENCODING": encoding},
        )
        return Outcome(done.returncode, done.stdout, done.stderr)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)
