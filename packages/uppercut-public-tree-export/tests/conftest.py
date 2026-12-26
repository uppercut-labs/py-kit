from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import pytest

PACKAGES: Final[Path] = Path(__file__).resolve().parents[2]
WORD: Final[str] = "quillfeather"
"""The made-up private word of these tests."""

SETTINGS: Final[str] = """
public = ["src/", "README.md", "LICENSE", "tools/*.sh"]
internal = ["notes/", "src/private/", "tools/"]

[commit]
name = "Sam Example"
email = "sam@example.com"
message = "Tide clock 1.0.0"
"""


@dataclass(frozen=True)
class Outcome:
    """What one run of the command did."""

    code: int
    out: str
    err: str


def git(folder: Path, *arguments: str) -> str:
    environment: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8", check=True, env=environment).stdout.strip()


class PrivateRepository:
    """A private repository with a little of everything."""

    def __init__(self, folder: Path) -> None:
        self.folder: Final[Path] = folder
        folder.mkdir()
        git(folder, "init", "-q", "-b", "main")
        git(folder, "config", "user.name", "Private Person")
        git(folder, "config", "user.email", "person@tidewick.io")
        self.write("README.md", "# Tide clock\n")
        self.write("LICENSE", "MIT License\n")
        self.write("src/clock.py", "print('tick')\n")
        self.write("src/private/plan.py", f"# {WORD}\n")
        self.write("notes/ideas.md", f"{WORD}\n")
        self.write("tools/build.sh", "#!/bin/sh\n").chmod(0o755)
        self.write("tools/deploy.py", f"# {WORD}\n")
        self.write("public-tree.toml", SETTINGS)
        self.commit(f"Work for {WORD}")

    def write(self, name: str, content: str | bytes) -> Path:
        path: Path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return path

    def commit(self, message: str = "Change files") -> str:
        git(self.folder, "add", "-A", "-f")
        git(self.folder, "commit", "-q", "-m", message)
        return git(self.folder, "rev-parse", "HEAD")


class Export(Protocol):
    """Runs the command in the private repository."""

    def __call__(self, *arguments: str | Path, env: dict[str, str] | None = None, cwd: Path = ...) -> Outcome: ...


@pytest.fixture
def private(tmp_path: Path) -> PrivateRepository:
    return PrivateRepository(tmp_path / "private")


@pytest.fixture
def out(tmp_path: Path) -> Path:
    return tmp_path / "public"


@pytest.fixture
def export(private: PrivateRepository, tmp_path: Path) -> Export:
    words: Path = tmp_path / "words.txt"
    words.write_text(f"{WORD}\n", encoding="utf-8")

    def run(*arguments: str | Path, env: dict[str, str] | None = None, cwd: Path = private.folder) -> Outcome:
        paths: str = os.pathsep.join(str(PACKAGES / name / "src") for name in ("uppercut-public-tree-export", "uppercut-publish-scan"))
        environment: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith(("GIT_", "PUBLISH_SCAN_"))}
        environment |= {"PYTHONPATH": paths, "PYTHONUTF8": "1", "PUBLISH_SCAN_WORDS": str(words), **(env or {})}
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-m", "uppercut_public_tree_export", *map(str, arguments)],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env=environment,
        )
        return Outcome(result.returncode, result.stdout, result.stderr)

    return run
