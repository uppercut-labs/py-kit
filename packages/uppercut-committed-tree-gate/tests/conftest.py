from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Final

import pytest

SOURCE: Final[Path] = Path(__file__).resolve().parents[1] / "src"

TREE_GATE: Final[tuple[str, ...]] = (sys.executable, "-m", "uppercut_committed_tree_gate")

GATE: Final[str] = """
protect = ["main", "release/*"]

[[step]]
name = "tests"
run = "sh check.sh"
"""


@dataclass(frozen=True)
class Outcome:
    """What one command did."""

    code: int
    text: str


def _unix_tools() -> tuple[str, ...]:
    """The steps here are shell scripts. On Windows, Git brings a shell and the tools they use."""
    return (str(git_for_windows() / "usr" / "bin"),) if os.name == "nt" else ()


def git_for_windows() -> Path:
    core: str = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
    return Path(core).parents[2]


class Project:
    """A repository with a gate file, a remote, and the real tree-gate command on PATH."""

    def __init__(self, folder: Path, root: Path, environment: dict[str, str]) -> None:
        self.folder: Final[Path] = folder
        self.root: Final[Path] = root
        self.log: Final[Path] = root / "log"
        self.scratch: Final[Path] = root / "scratch"
        self.environment: Final[dict[str, str]] = {name: value for name, value in environment.items() if not name.startswith("GIT_")} | {
            "GIT_CONFIG_GLOBAL": str(root / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": os.pathsep.join((str(root / "bin"), *_unix_tools(), environment["PATH"])),
            "PYTHONPATH": str(SOURCE),
            "TMPDIR": str(self.scratch),
            "STEP_LOG": str(self.log),
        }

    def run(self, *command: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> Outcome:
        # Found on the PATH the command gets. Windows would look on the one of this process.
        environment: dict[str, str] = self.environment | (env or {})
        program: str = shutil.which(command[0], path=environment["PATH"]) or command[0]
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [program, *command[1:]],
            cwd=cwd or self.folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            check=False,
            env=environment,
        )
        return Outcome(result.returncode, result.stdout)

    def git(self, *arguments: str, cwd: Path | None = None) -> str:
        outcome: Outcome = self.run("git", *arguments, cwd=cwd)
        assert outcome.code == 0, outcome.text
        return outcome.text.strip()

    def gate(self, *arguments: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> Outcome:
        return self.run(*TREE_GATE, *arguments, env=env, cwd=cwd)

    def push(self, *arguments: str) -> Outcome:
        return self.run("git", "push", "origin", *arguments)

    def write(self, name: str, content: str) -> Path:
        path: Path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def commit(self, message: str = "Change files") -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def on_remote(self, ref: str) -> str:
        """What the remote holds under a name, or an empty text."""
        return self.run("git", "--git-dir", str(self.root / "remote.git"), "rev-parse", "--verify", "--quiet", ref).text.strip()

    def logged(self) -> list[str]:
        """The lines the steps wrote."""
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


@pytest.fixture(autouse=True)
def hangup_is_heard() -> Iterator[None]:
    """A shell without a terminal can start everything with SIGHUP ignored, and every child inherits that."""
    if sys.platform == "win32":
        yield
        return
    before: signal.Handlers | int | Callable[[int, FrameType | None], object] | None = signal.signal(signal.SIGHUP, signal.SIG_DFL)
    yield
    signal.signal(signal.SIGHUP, before)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    folder: Path = tmp_path / "project"
    for name in ("project", "bin", "scratch"):
        (tmp_path / name).mkdir()
    command: Path = tmp_path / "bin/tree-gate"
    command.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m uppercut_committed_tree_gate "$@"\n', encoding="utf-8", newline="\n")
    command.chmod(0o755)
    (tmp_path / "gitconfig").write_text("[user]\nname = Sam Example\nemail = sam@example.com\n", encoding="utf-8")
    made: Project = Project(folder, tmp_path, dict(os.environ))
    made.git("init", "-q", "--bare", "-b", "main", str(tmp_path / "remote.git"))
    made.git("init", "-q", "-b", "main")
    made.git("remote", "add", "origin", str(tmp_path / "remote.git"))
    made.write("gate.toml", GATE)
    made.write("check.sh", 'echo ran >> "$STEP_LOG"\ngrep -q good state.txt\n')
    made.write("state.txt", "good\n")
    made.commit("Start")
    return made
