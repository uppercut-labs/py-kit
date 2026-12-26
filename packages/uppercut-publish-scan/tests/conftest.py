from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import pytest

SOURCE: Final[Path] = Path(__file__).resolve().parents[1] / "src"
WORD: Final[str] = "quillfeather"
"""The made-up private word of these tests."""


@dataclass(frozen=True)
class Outcome:
    """What one run of the command did."""

    code: int
    out: str
    err: str


class Project:
    """A git repository in a temporary folder."""

    def __init__(self, folder: Path) -> None:
        self.folder: Final[Path] = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Sam Example")
        self.git("config", "user.email", "sam@example.com")

    def git(self, *arguments: str, stdin: str | None = None) -> str:
        clean: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        clean |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(
            ["git", *arguments], cwd=self.folder, input=stdin, capture_output=True, text=True, encoding="utf-8", check=True, env=clean
        ).stdout.strip()

    def write(self, name: str, content: str | bytes) -> Path:
        path: Path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return path

    def commit(self, name: str, content: str | bytes, message: str = "Change a file") -> str:
        self.write(name, content)
        self.git("add", "-A", "-f")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


class Scan(Protocol):
    """Runs the command; `cwd` is the project unless given."""

    def __call__(self, *arguments: str | Path, cwd: Path = ..., env: dict[str, str] | None = None) -> Outcome: ...


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path / "project")


@pytest.fixture
def words(tmp_path: Path) -> Path:
    path: Path = tmp_path / "words.txt"
    path.write_text(f"# names that stay inside\n{WORD}\n", encoding="utf-8")
    return path


@pytest.fixture
def scan(project: Project) -> Scan:
    """Run the real command in the project."""

    def run(*arguments: str | Path, cwd: Path = project.folder, env: dict[str, str] | None = None) -> Outcome:
        environment: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("PUBLISH_SCAN_")}
        environment |= {"PYTHONPATH": str(SOURCE), "PYTHONUTF8": "1", **(env or {})}
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-m", "uppercut_publish_scan", *map(str, arguments)],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env=environment,
        )
        return Outcome(result.returncode, result.stdout, result.stderr)

    return run
