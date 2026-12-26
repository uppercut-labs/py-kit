"""The command, run as a program."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from .test_policy import GOOD

SOURCE: Final[Path] = Path(__file__).resolve().parent.parent / "src"


def run(*arguments: str, folder: Path, programs: Path | None = None) -> subprocess.CompletedProcess[str]:
    path: str = f"{programs}{os.pathsep}{os.environ['PATH']}" if programs else os.environ["PATH"]
    return subprocess.run(
        [sys.executable, "-m", "uppercut_actions_policy", *arguments],
        cwd=folder,
        check=False,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONPATH": str(SOURCE), "PATH": path},
    )


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    folder: Path = tmp_path / "repository"
    (folder / ".github" / "workflows").mkdir(parents=True)
    (folder / ".github" / "workflows" / "check.yml").write_text(GOOD, encoding="utf-8")
    return folder


def test_public_passes_and_private_fails_with_the_place(repository: Path) -> None:
    passed: subprocess.CompletedProcess[str] = run("--visibility", "public", folder=repository)
    assert (passed.returncode, passed.stdout) == (0, "")
    assert "checked 1 workflow file(s): no finding(s)" in passed.stderr
    failed: subprocess.CompletedProcess[str] = run("--visibility", "private", folder=repository)
    assert failed.returncode == 1
    assert failed.stdout == (
        ".github/workflows/check.yml:13: hosted-in-private: ubuntu-latest is GitHub's, and this repository is private\n"
    )


def test_visibility_has_to_be_said(repository: Path) -> None:
    result: subprocess.CompletedProcess[str] = run(folder=repository)
    assert result.returncode == 2
    assert "--visibility public or --visibility private" in result.stderr


def test_checking_nothing_is_not_a_pass(repository: Path, tmp_path: Path) -> None:
    empty: Path = tmp_path / "empty"
    empty.mkdir()
    result: subprocess.CompletedProcess[str] = run("--visibility", "public", str(repository), "empty", folder=tmp_path)
    assert result.returncode == 2
    assert "empty has no workflow files, so nothing was checked" in result.stderr
    assert run("--visibility", "public", "--no-workflows-ok", "empty", folder=tmp_path).returncode == 0
    assert run("--visibility", "public", "--no-workflows-ok", "missing", folder=tmp_path).returncode == 2


def test_json(repository: Path) -> None:
    (repository / ".github" / "workflows" / "second.yaml").write_text("on: push\n", encoding="utf-8")
    result: subprocess.CompletedProcess[str] = run("--visibility", "public", "--json", folder=repository)
    assert result.returncode == 1
    report: dict[str, object] = json.loads(result.stdout)
    assert report["checked"] == 2
    assert report["findings"] == [
        {
            "file": ".github/workflows/second.yaml",
            "line": 1,
            "rule": "unreadable",
            "message": "not a workflow: it has no jobs",
        }
    ]


def test_a_file_that_is_not_text_stops_the_check(repository: Path) -> None:
    (repository / ".github" / "workflows" / "bad.yml").write_bytes(b"\xff\xfe\x00")
    result: subprocess.CompletedProcess[str] = run("--visibility", "public", folder=repository)
    assert result.returncode == 2
    assert "could not read" in result.stderr


@pytest.mark.parametrize(("answer", "code"), [("PRIVATE", 1), ("INTERNAL", 1), ("PUBLIC", 0), ("", 2)])
def test_ask_takes_the_visibility_from_gh(repository: Path, tmp_path: Path, answer: str, code: int) -> None:
    """gh is a stand-in here, because the real one needs a sign-in."""
    programs: Path = tmp_path / "bin"
    programs.mkdir()
    if os.name == "nt":
        (programs / "gh.cmd").write_text(f"@echo({answer}\n", encoding="utf-8")
    gh: Path = programs / "gh"
    gh.write_text(f"#!/bin/sh\necho '{answer}'\n", encoding="utf-8")
    gh.chmod(0o755)
    assert run("--visibility", "ask", folder=repository, programs=programs).returncode == code


def test_without_ask_it_starts_no_other_program(repository: Path) -> None:
    script: str = (
        "import sys\n"
        "def watch(event, details):\n"
        "    if event in ('subprocess.Popen', 'socket.connect', 'socket.getaddrinfo'):\n"
        "        sys.exit(9)\n"
        "sys.addaudithook(watch)\n"
        "from uppercut_actions_policy.cli import main\n"
        "sys.exit(main(['--visibility', 'private']))\n"
    )
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repository,
        check=False,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONPATH": str(SOURCE)},
    )
    assert result.returncode == 1, result.stderr
