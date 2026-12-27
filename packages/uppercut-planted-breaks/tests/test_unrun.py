"""Finding test files that nothing runs, with real test runners."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from uppercut_planted_breaks.cli import main

from .conftest import commit_all, git, snapshot, write_script

needs_node: pytest.MarkDecorator = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


@pytest.fixture
def mixed(tmp_path: Path, scratch_home: Path) -> Path:
    """Node, Python and shell tests, one of each kind in a place its runner does not look."""
    folder: Path = tmp_path / "mixed"
    files: dict[str, str] = {
        "package.json": '{"type": "module", "scripts": {"test": "node --test \\"tests/*.test.ts\\""}}',
        "tests/one.test.ts": 'import test from "node:test";\ntest("one", (): void => {});\n',
        "tests/two.test.ts": 'import test from "node:test";\ntest("two", (): void => {});\n',
        "tests/three.test.mjs": 'import test from "node:test";\ntest("three", () => {});\n',
        "py/test_a.py": "import unittest\n\nclass A(unittest.TestCase):\n    def test_a(self) -> None: ...\n",
        "other/test_b.py": "raise SystemExit(0)\n",
        "sh/test_c.sh": "#!/bin/sh\nexit 0\n",
        "sh/test_d.sh": "#!/bin/sh\nexit 0\n",
        "check.sh": f"set -e\nnpm test\n'{Path(sys.executable).as_posix()}' -m unittest discover -s py\n./sh/test_c.sh\n",
        ".gitignore": "ignored/\n",
        "ignored/test_x.py": "",
    }
    for name, text in files.items():
        path: Path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    (folder / "sh" / "test_c.sh").chmod(0o755)
    git(folder, "init", "-q", "-b", "main")
    commit_all(folder)
    return folder


@needs_node
def test_it_names_the_files_nothing_runs(mixed: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before: dict[str, bytes] = snapshot(mixed)
    assert main(["unrun", "--root", str(mixed), "--", "sh", "check.sh"]) == 1
    lines: list[str] = capsys.readouterr().out.splitlines()
    assert lines == [
        "unrun    other/test_b.py",
        "unrun    sh/test_d.sh",
        "unrun    tests/three.test.mjs",
        "4 run, 3 unrun, 0 ignored by: sh check.sh",
    ]
    assert snapshot(mixed) == before


@needs_node
def test_exemptions_need_a_reason_and_a_file(mixed: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exempt: list[str] = ["--except", "tests/*.mjs=needs a phone", "--except", "*/test_[bd].*=kept for later"]
    assert main(["unrun", "--root", str(mixed), *exempt, "--", "sh", "check.sh"]) == 0
    assert "exempt   tests/three.test.mjs (needs a phone)" in capsys.readouterr().out
    assert main(["unrun", "--root", str(mixed), "--except", "tests/*.mjs", "--", "true"]) == 2
    assert main(["unrun", "--root", str(mixed), "--except", "gone/*=old", "--", "true"]) == 2
    assert "matches no test file" in capsys.readouterr().err


def test_a_check_that_throws_its_exit_code_away_is_caught(
    tmp_path: Path, scratch_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "test_a.sh").write_text("exit 0\n", encoding="utf-8", newline="\n")
    assert main(["unrun", "--root", str(tmp_path / "work"), "--", "sh", "-c", "sh test_a.sh || true"]) == 1
    assert "ignored  test_a.sh (it failed and the check still passed)" in capsys.readouterr().out


@pytest.mark.parametrize("with_git", [True, False])
def test_the_real_files_behind_a_linked_folder_are_never_replaced(
    tmp_path: Path, scratch_home: Path, with_git: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    folder: Path = tmp_path / "work"
    (folder / "deps" / "one").mkdir(parents=True)
    write_script(folder / "test_a.sh", "exit 0\n")
    write_script(folder / "deps" / "one" / "test_dep.sh", "echo the real one\n")
    if with_git:
        git(folder, "init", "-q", "-b", "main")
        commit_all(folder)
    before: dict[str, bytes] = snapshot(folder)
    assert main(["unrun", "--root", str(folder), "--link", "deps", "--", "sh", "test_a.sh"]) == 0
    assert capsys.readouterr().out == "1 run, 0 unrun, 0 ignored by: sh test_a.sh\n"
    assert snapshot(folder) == before


def test_a_test_file_that_is_a_link_to_a_real_file_is_refused(
    tmp_path: Path, scratch_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder: Path = tmp_path / "work"
    folder.mkdir()
    shared: Path = tmp_path / "shared.sh"
    write_script(shared, "exit 0\n")
    (folder / "test_a.sh").symlink_to(shared)
    write_script(folder / "test_b.sh", "exit 0\n")
    git(folder, "init", "-q", "-b", "main")
    commit_all(folder)
    command: list[str] = ["--", "sh", "-c", "sh test_a.sh && sh test_b.sh"]
    assert main(["unrun", "--root", str(folder), *command]) == 2
    assert "test_a.sh is a link to a file outside the scratch copy" in capsys.readouterr().err
    assert shared.read_text(encoding="utf-8") == "exit 0\n"
    assert main(["unrun", "--root", str(folder), "--except", "test_a.sh=shared", *command]) == 0


def test_quoting_a_test_file_is_not_running_it(
    tmp_path: Path, scratch_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "test_a.py").write_text("print('hi')\n", encoding="utf-8", newline="\n")
    # A linter prints the source of a line it dislikes.
    check: str = "cat test_a.py; grep -q print test_a.py"
    assert main(["unrun", "--root", str(tmp_path / "work"), "--", "sh", "-c", check]) == 2
    assert "failed without running a planted test file" in capsys.readouterr().err


def test_what_cannot_be_judged_is_never_a_pass(
    tmp_path: Path, scratch_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder: Path = tmp_path / "work"
    folder.mkdir()
    assert main(["unrun", "--root", str(folder), "--", "true"]) == 2
    assert "no test files" in capsys.readouterr().err
    (folder / "test_a.sh").write_text("exit 0\n", encoding="utf-8", newline="\n")
    assert main(["unrun", "--root", str(folder), "--", "false"]) == 2
    assert "false fails already" in capsys.readouterr().err
    assert main(["unrun", "--root", str(folder), "--tests", "*.sh", "--", "sh", "test_a.sh"]) == 0
    (folder / "a.zig").write_text("", encoding="utf-8", newline="\n")
    assert main(["unrun", "--root", str(folder), "--tests", "*.zig", "--", "true"]) == 2
    assert "do not know how to write a failing .zig file" in capsys.readouterr().err
