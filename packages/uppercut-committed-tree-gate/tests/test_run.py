"""Checking one commit by hand."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from uppercut_committed_tree_gate import ConfigError, parse_gate

from .conftest import GATE, TREE_GATE, Outcome, Project


def test_a_good_commit_passes(project: Project) -> None:
    outcome: Outcome = project.gate("run")
    assert outcome.code == 0
    assert "ok    tests" in outcome.text


def test_it_checks_the_commit_and_not_what_is_on_disk(project: Project) -> None:
    project.write("state.txt", "bad\n")
    outcome: Outcome = project.gate("run")
    assert outcome.code == 0
    assert "not part of the check" in outcome.text
    project.commit("Break it")
    project.write("state.txt", "good\n")
    outcome = project.gate("run")
    assert outcome.code == 1
    assert "FAIL  tests" in outcome.text


def test_a_file_that_was_never_added_makes_it_fail(project: Project) -> None:
    project.write("check.sh", "cat helper.txt\n")
    project.git("commit", "-qam", "Use a helper")
    project.write("helper.txt", "here on disk only\n")
    outcome: Outcome = project.gate("run")
    assert outcome.code == 1
    assert "helper.txt" in outcome.text


def test_files_marked_export_ignore_are_there(project: Project) -> None:
    project.write(".gitattributes", "tests export-ignore\n")
    project.write("tests/a.txt", "x\n")
    project.write("check.sh", "cat tests/a.txt\n")
    project.commit()
    assert project.gate("run").code == 0


def test_a_step_can_use_git_and_cannot_reach_the_repository(project: Project) -> None:
    project.git("push", "-q", "origin", "main")
    project.git("tag", "v1")
    project.write(
        "check.sh",
        "set -e\ngit log --oneline origin/main\ngit describe --tags\ngit config user.name Step\ngit commit -q --allow-empty -m 'from a step'\ngit branch from-a-step\n",
    )
    commit: str = project.commit()
    assert project.gate("run").code == 0
    assert project.git("rev-parse", "HEAD") == commit
    assert "from-a-step" not in project.git("branch", "--list")
    assert project.git("config", "user.name") == "Sam Example"
    assert project.git("worktree", "list").count("\n") == 0


def test_the_variables_of_a_git_hook_do_not_reach_a_step(project: Project) -> None:
    project.write("check.sh", "git config user.name Step\ngit commit -q --allow-empty -m 'from a step'\n")
    commit: str = project.commit()
    hook: dict[str, str] = {"GIT_DIR": str(project.folder / ".git"), "GIT_INDEX_FILE": str(project.folder / ".git/index")}
    assert project.gate("run", env=hook).code == 0
    assert project.git("rev-parse", "HEAD") == commit
    assert project.git("config", "user.name") == "Sam Example"


def test_nothing_is_left_behind(project: Project) -> None:
    project.gate("run")
    project.write("state.txt", "bad\n")
    project.commit()
    project.gate("run")
    assert list(project.scratch.iterdir()) == []


@pytest.mark.parametrize("name", ["SIGBREAK"] if sys.platform == "win32" else ["SIGTERM", "SIGHUP"])
def test_a_stopped_run_ends_its_step_and_leaves_nothing(project: Project, name: str) -> None:
    project.write("check.sh", 'echo started >> "$STEP_LOG"\nsleep 3\necho finished >> "$STEP_LOG"\n')
    project.commit()
    seen: int = signal.Signals[name]
    stop: int = seen
    group: int = 0
    if sys.platform == "win32":
        stop, group = signal.CTRL_BREAK_EVENT, subprocess.CREATE_NEW_PROCESS_GROUP
    with subprocess.Popen(
        [*TREE_GATE, "run"], cwd=project.folder, env=project.environment, stderr=subprocess.DEVNULL, creationflags=group
    ) as process:
        deadline: float = time.monotonic() + 30
        while not project.logged() and time.monotonic() < deadline:
            time.sleep(0.05)
        process.send_signal(stop)
        assert process.wait(timeout=20) == 128 + seen
    time.sleep(3)
    assert project.logged() == ["started"]
    assert list(project.scratch.iterdir()) == []


def test_a_step_that_takes_too_long_is_stopped_with_what_it_started(project: Project) -> None:
    project.write("gate.toml", GATE + "timeout_seconds = 1\n")
    project.write("check.sh", '(sleep 3; echo late >> "$STEP_LOG") &\nwait\n')
    project.commit()
    outcome: Outcome = project.gate("run")
    assert outcome.code == 1
    assert "stopped after 1 seconds" in outcome.text
    time.sleep(3)
    assert project.logged() == []


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows a job holds everything the step starts")
def test_a_program_that_left_the_group_of_the_step_is_stopped_too(project: Project) -> None:
    project.write("gate.toml", GATE.replace("sh check.sh", "python3 browser.py") + "timeout_seconds = 1\n")
    # As browser drivers start a browser, so that Ctrl+C in the terminal does not reach it.
    late: str = """'sleep 3; echo late >> "$STEP_LOG"'"""
    project.write("browser.py", f"import subprocess\nsubprocess.run(['sh', '-c', {late}], start_new_session=True)\n")
    project.commit()
    assert "stopped after 1 seconds" in project.gate("run").text
    time.sleep(3)
    assert project.logged() == []


def test_a_commit_that_passed_is_not_checked_again(project: Project) -> None:
    project.gate("run")
    assert "already passed" in project.gate("run").text
    assert project.logged() == ["ran"]
    project.gate("run", "--fresh")
    assert project.logged() == ["ran", "ran"]


def test_a_commit_that_failed_is_checked_again(project: Project) -> None:
    project.write("state.txt", "bad\n")
    project.commit()
    assert [project.gate("run").code, project.gate("run").code] == [1, 1]
    assert project.logged() == ["ran", "ran"]


def test_the_first_failure_stops_the_rest(project: Project) -> None:
    project.write("gate.toml", '[[step]]\nname = "a"\nrun = "false"\n\n[[step]]\nname = "b"\nrun = "sh check.sh"\n')
    project.commit()
    assert project.gate("run").code == 1
    assert project.logged() == []


def test_a_missing_program_fails_and_does_not_skip(project: Project) -> None:
    project.write("gate.toml", '[[step]]\nname = "lint"\nrun = "no-such-linter --all"\n')
    project.commit()
    outcome: Outcome = project.gate("run")
    assert outcome.code == 1
    assert "no-such-linter was not found" in outcome.text


@pytest.mark.skipif(os.name == "nt", reason="Windows starts programs, not scripts by their first line")
def test_a_script_of_the_commit_can_be_a_step(project: Project) -> None:
    project.write("gate.toml", '[[step]]\nname = "script"\nrun = "./tools/check"\n')
    project.write("tools/check", "#!/bin/sh\nexit 0\n").chmod(0o755)
    project.commit()
    (project.folder / "tools/check").unlink()
    assert project.gate("run").code == 0


# Steps that do not always run


def test_if_exists_leaves_a_step_out_and_nothing_left_is_a_failure(project: Project) -> None:
    project.write("gate.toml", GATE + '\n[[step]]\nname = "web"\nrun = "false"\nif_exists = "web/"\n')
    project.commit()
    outcome: Outcome = project.gate("run")
    assert outcome.code == 0
    assert "skip  web: the commit has no web/" in outcome.text
    project.write("gate.toml", '[[step]]\nname = "web"\nrun = "false"\nif_exists = "web/"\n')
    project.commit()
    outcome = project.gate("run")
    assert outcome.code == 2
    assert "nothing was checked" in outcome.text


def test_if_changed_compares_with_the_base(project: Project) -> None:
    project.write("gate.toml", GATE + '\n[[step]]\nname = "scripts"\nrun = "false"\nif_changed = ["scripts", ":!scripts/hooks"]\n')
    project.write("scripts/a.sh", "a\n")
    base: str = project.commit()
    project.write("scripts/hooks/pre-push", "b\n")
    project.commit()
    assert "skip  scripts: nothing it watches changed" in project.gate("run", "--base", base).text
    assert project.gate("run").code == 1  # nothing to compare with, so it runs
    project.write("scripts/a.sh", "changed\n")
    project.commit()
    assert project.gate("run", "--base", base).code == 1
    assert project.gate("run", "--base", "nowhere").code == 2


def test_a_step_knows_its_commit_and_base(project: Project) -> None:
    base: str = project.git("rev-parse", "HEAD")
    project.write("check.sh", 'echo "$TREE_GATE_COMMIT $TREE_GATE_BASE" >> "$STEP_LOG"\n')
    commit: str = project.commit()
    project.gate("run", "--base", base)
    assert project.logged() == [f"{commit} {base}"]


# Shared folders


def test_a_shared_folder_comes_from_the_working_copy_and_survives(project: Project) -> None:
    project.write(".gitignore", "node_modules\n")
    project.write("gate.toml", 'share = ["node_modules"]\n' + GATE)
    project.write("check.sh", "cat node_modules/tool/index.js\n")
    project.commit()
    outcome: Outcome = project.gate("run")
    assert outcome.code == 2
    assert "install it first" in outcome.text
    tool: Path = project.write("node_modules/tool/index.js", "x\n")
    assert project.gate("run").code == 0
    assert tool.read_text(encoding="utf-8") == "x\n"


def test_a_shared_folder_may_not_hide_committed_files(project: Project) -> None:
    project.write("vendor/a.txt", "x\n")
    project.write("gate.toml", 'share = ["vendor"]\n' + GATE)
    project.commit()
    assert project.gate("run").code == 2


# What cannot run


def test_no_gate_file_is_not_a_pass(project: Project) -> None:
    project.git("rm", "-q", "gate.toml")
    project.git("commit", "-qm", "Drop the gate")
    outcome: Outcome = project.gate("run")
    assert outcome.code == 2
    assert "nothing to check it with" in outcome.text


def test_outside_a_repository(project: Project) -> None:
    assert project.gate("run", cwd=project.root / "bin").code == 2
    assert project.gate("run", "nowhere").code == 2


def test_it_works_from_a_worktree_and_a_shallow_clone(project: Project) -> None:
    project.write("other.txt", "x\n")
    project.commit("Second")
    tree: Path = project.root / "tree"
    project.git("worktree", "add", "-q", str(tree))
    assert project.gate("run", cwd=tree).code == 0
    shallow: Path = project.root / "shallow"
    project.git("clone", "-q", "--depth", "1", project.folder.as_uri(), str(shallow))
    outcome: Outcome = project.gate("run", cwd=shallow)
    assert outcome.code == 0, outcome.text


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "check nothing"),
        ("step = 1", "check nothing"),
        ("[[step]]\nname = 'a'", "needs run"),
        ("[[step]]\nrun = 'a'", "needs name"),
        ("[[step]]\nname = 'a'\nrun = 'a \"b'", "cannot be read"),
        ("[[step]]\nname = 'a'\nrun = 'a'\nif_exist = 'b'", "if_exist"),
        ("[[step]]\nname = 'a'\nrun = 'a'\ntimeout_seconds = 0", "above 0"),
        ("share = ['../x']\n[[step]]\nname = 'a'\nrun = 'a'", "inside the repository"),
        ("protect = 'main'\n[[step]]\nname = 'a'\nrun = 'a'", "list of texts"),
        ("[[step", "not valid TOML"),
    ],
)
def test_wrong_gate_files_are_refused(text: str, problem: str) -> None:
    with pytest.raises(ConfigError, match=problem):
        parse_gate(text)
