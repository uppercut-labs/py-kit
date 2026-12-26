"""The hook, driven by real pushes to a real remote."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from .conftest import GATE, Outcome, Project, git_for_windows


@pytest.fixture
def hooked(project: Project) -> Project:
    assert project.gate("install").code == 0
    return project


def test_a_good_commit_is_pushed_after_its_checks(hooked: Project) -> None:
    outcome: Outcome = hooked.push("main")
    assert outcome.code == 0, outcome.text
    assert hooked.on_remote("main") == hooked.git("rev-parse", "HEAD")
    assert hooked.logged() == ["ran"]


def test_a_bad_commit_stops_at_a_protected_branch(hooked: Project) -> None:
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    hooked.write("state.txt", "good\n")
    outcome: Outcome = hooked.push("main")
    assert outcome.code != 0
    assert "PUSH REFUSED" in outcome.text
    assert hooked.on_remote("main") == ""


def test_elsewhere_it_only_warns(hooked: Project) -> None:
    hooked.git("checkout", "-q", "-b", "idea")
    hooked.write("state.txt", "bad\n")
    commit: str = hooked.commit()
    outcome: Outcome = hooked.push("idea")
    assert outcome.code == 0
    assert "warning" in outcome.text
    assert hooked.on_remote("idea") == commit


def test_the_name_on_the_remote_decides(hooked: Project) -> None:
    hooked.git("checkout", "-q", "-b", "idea")
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    assert hooked.push("idea:main").code != 0
    assert hooked.push("idea:release/1").code != 0


def test_without_protect_every_branch_is_protected(hooked: Project) -> None:
    hooked.write("gate.toml", GATE.replace('protect = ["main", "release/*"]', ""))
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    assert hooked.push("HEAD:refs/heads/idea").code != 0


def test_a_branch_that_is_not_checked_out_is_checked_as_itself(hooked: Project) -> None:
    hooked.git("checkout", "-q", "-b", "release/1")
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    hooked.git("checkout", "-q", "main")
    assert hooked.push("release/1").code != 0
    assert hooked.push("main").code == 0


@pytest.mark.parametrize("options", [("tag", "v1"), ("tag", "-a", "v1", "-m", "One")])
def test_a_tag_is_checked_like_a_protected_branch(hooked: Project, options: tuple[str, ...]) -> None:
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    hooked.git(*options)
    assert hooked.push("v1").code != 0
    assert hooked.on_remote("v1") == ""


def test_every_branch_of_a_push_is_checked(hooked: Project) -> None:
    hooked.git("branch", "release/1")
    hooked.write("state.txt", "bad\n")
    hooked.commit()
    assert hooked.push("release/1", "main").code != 0
    assert hooked.on_remote("release/1") == ""


def test_a_commit_without_a_gate_file_is_refused(hooked: Project) -> None:
    hooked.git("rm", "-q", "gate.toml")
    hooked.git("commit", "-qm", "Drop the gate")
    outcome: Outcome = hooked.push("HEAD:refs/heads/idea")
    assert outcome.code != 0
    assert "could not be checked" in outcome.text


def test_a_deletion_needs_no_check(hooked: Project) -> None:
    hooked.push("main:refs/heads/idea")
    assert hooked.push("--delete", "idea").code == 0
    assert hooked.logged() == ["ran"]


def test_a_new_branch_is_compared_with_where_it_left_main(hooked: Project) -> None:
    hooked.write("gate.toml", GATE + '\n[[step]]\nname = "docs"\nrun = "false"\nif_changed = ["docs"]\n')
    hooked.write("docs/a.md", "a\n")
    hooked.commit()
    hooked.run("git", "push", "-q", "--no-verify", "origin", "main")
    hooked.git("checkout", "-q", "-b", "release/1")
    hooked.write("other.txt", "x\n")
    hooked.commit()
    outcome: Outcome = hooked.push("release/1")
    assert outcome.code == 0, outcome.text
    assert "skip  docs" in outcome.text
    hooked.write("docs/a.md", "b\n")
    hooked.commit()
    assert hooked.push("release/1").code != 0


def test_a_push_that_changes_nothing_a_step_watches_passes(hooked: Project) -> None:
    hooked.write("gate.toml", GATE + 'if_changed = ["src"]\n')
    hooked.commit()
    hooked.push("main")
    hooked.write("README.md", "x\n")
    hooked.commit()
    outcome: Outcome = hooked.push("main")
    assert outcome.code == 0
    assert "no step is needed" in outcome.text


def test_the_hook_refuses_when_tree_gate_is_gone(hooked: Project) -> None:
    program: str | None = shutil.which("git")
    assert program is not None
    folders: str = os.pathsep.join((str(Path(program).parent), "/usr/bin", "/bin"))
    if os.name == "nt":
        folders = str(git_for_windows() / "cmd")
    outcome: Outcome = hooked.run("git", "push", "origin", "main", env={"PATH": folders})
    assert outcome.code != 0
    assert "tree-gate is not on PATH" in outcome.text
    assert hooked.on_remote("main") == ""


def test_a_push_from_a_worktree_is_checked(hooked: Project) -> None:
    tree: Path = hooked.root / "tree"
    hooked.git("worktree", "add", "-q", "-b", "release/1", str(tree))
    (tree / "state.txt").write_text("bad\n", encoding="utf-8")
    hooked.git("commit", "-qam", "Break it", cwd=tree)
    assert hooked.run("git", "push", "origin", "release/1", cwd=tree).code != 0


# Installing


def test_install_status_uninstall(project: Project) -> None:
    assert project.gate("status").code == 1
    assert project.gate("install").code == 0
    assert project.gate("install").code == 0
    assert project.gate("status").code == 0
    assert project.gate("uninstall").code == 0
    assert project.gate("status").code == 1
    assert "no hook" in project.gate("uninstall").text


def test_a_hook_of_someone_else_stays(project: Project) -> None:
    hook: Path = project.write(".git/hooks/pre-push", "#!/bin/sh\nexit 0\n")
    assert project.gate("install").code == 2
    assert project.gate("uninstall").code == 2
    assert project.gate("status").code == 1
    assert hook.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"


def test_a_hooks_folder_of_the_repository_is_used_and_a_global_one_is_not(project: Project) -> None:
    project.git("config", "core.hooksPath", "tools/hooks")
    assert project.gate("install").code == 0
    assert (project.folder / "tools/hooks/pre-push").is_file()
    project.git("config", "--unset", "core.hooksPath")
    project.git("config", "--global", "core.hooksPath", str(project.root / "everywhere"))
    outcome: Outcome = project.gate("install")
    assert outcome.code == 2
    assert not (project.root / "everywhere").exists()


def test_run_by_hand_with_the_wrong_input(project: Project) -> None:
    result: Outcome = project.run("sh", "-c", "echo hello | tree-gate pre-push")
    assert result.code == 2
