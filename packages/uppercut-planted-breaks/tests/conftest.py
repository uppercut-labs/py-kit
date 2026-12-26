"""Small real projects, each in its own Git repository."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Final, TypeAlias

import pytest

# The project under test: a shell script with a limit, and a shell check that reads it.
LIMIT_SCRIPT: Final[str] = "#!/bin/sh\nLIMIT=10\necho $LIMIT\n"
LIMIT_CHECK: Final[str] = """\
#!/bin/sh
found=$(sh limit.sh)
if [ "$found" -gt 10 ]; then
  echo "FAIL limit: $found is over 10"
  exit 1
fi
echo "limit is fine"
"""

NEW_GROUP: Final[int] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

# It says its own process id, because the one a shell on Windows prints means nothing outside that shell.
SLEEPER: Final[str] = """\
import os, pathlib, sys, time
file = pathlib.Path(sys.argv[1])
draft = file.with_suffix(".new")
draft.write_text(str(os.getpid()))
draft.replace(file)
time.sleep(float(sys.argv[2]))
"""

WriteList: TypeAlias = Callable[[str], Path]


def git(folder: Path, *arguments: str) -> str:
    identity: list[str] = ["-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    done: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", *identity, *arguments], cwd=folder, capture_output=True, encoding="utf-8", check=True
    )
    return done.stdout


def commit_all(folder: Path) -> None:
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "state")


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every byte of a folder, its .git included."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()
    }


@pytest.fixture(autouse=True)
def unix_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checks here are shell scripts. On Windows, Git brings a shell and the tools they use."""
    if os.name == "nt":
        core: str = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        tools: Path = Path(core).parents[2] / "usr" / "bin"
        if shutil.which("sh", path=str(tools)) is None:
            pytest.skip("Git for Windows has no shell here")
        monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")


def write_script(path: Path, text: str) -> None:
    """With line feeds on every system, as a shell needs them."""
    path.write_text(text, encoding="utf-8", newline="\n")


def sleeper(project: Path, pid_file: Path) -> str:
    """The start of a shell command that sleeps for the seconds given after it."""
    write_script(project / "sleeper.py", SLEEPER)
    return f"'{Path(sys.executable).as_posix()}' sleeper.py '{pid_file.as_posix()}'"


@pytest.fixture
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where scratch copies go, so a test can see that none is left."""
    home: Path = tmp_path / "scratch"
    home.mkdir()
    monkeypatch.setenv("TMPDIR", str(home))
    monkeypatch.setattr("tempfile.tempdir", None)
    return home


@pytest.fixture
def project(tmp_path: Path, scratch_home: Path) -> Path:
    folder: Path = tmp_path / "limits"
    folder.mkdir()
    write_script(folder / "limit.sh", LIMIT_SCRIPT)
    write_script(folder / "check.sh", LIMIT_CHECK)
    git(folder, "init", "-q", "-b", "main")
    commit_all(folder)
    return folder


@pytest.fixture
def write_list(project: Path) -> WriteList:
    def write(text: str) -> Path:
        path: Path = project / "planted-breaks.toml"
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        return path

    return write
