"""Judging breaks, through the command as a person runs it."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

import pytest

from uppercut_planted_breaks.cli import main

from .conftest import LIMIT_SCRIPT, NEW_GROUP, WriteList, commit_all, git, sleeper, snapshot

STOPS: Final[list[int]] = (
    [signal.CTRL_BREAK_EVENT] if sys.platform == "win32" else [signal.SIGINT, signal.SIGTERM, signal.SIGHUP]
)
SOURCE: Final[Path] = Path(__file__).resolve().parent.parent / "src"

GOOD: Final[str] = """\
    check = ["sh", "check.sh"]

    [[break]]
    name = "the limit is raised"
    expect = "FAIL limit"
    [[break.edit]]
    file = "limit.sh"
    old = "LIMIT=10"
    new = "LIMIT=11"
    """


def one_break(edit: str, *, check: str = '["sh", "check.sh"]', expect: str = "FAIL limit", more: str = "") -> str:
    return f'[[break]]\nname = "it"\ncheck = {check}\nexpect = "{expect}"\n{more}\n[[break.edit]]\n{edit}\n'


RAISED: Final[str] = 'file = "limit.sh"\nold = "LIMIT=10"\nnew = "LIMIT=11"'
UNNOTICED: Final[str] = 'file = "limit.sh"\nold = "LIMIT=10"\nnew = "LIMIT=9"'


def test_a_caught_break_passes_and_leaves_everything_as_it_was(
    project: Path, write_list: WriteList, scratch_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    listed: Path = write_list(GOOD)
    before: dict[str, bytes] = snapshot(project)
    assert main(["run", str(listed)]) == 0
    assert "caught       the limit is raised: FAIL limit: 11 is over 10" in capsys.readouterr().out
    assert snapshot(project) == before
    assert list(scratch_home.iterdir()) == []


def test_a_break_the_check_does_not_notice_fails(write_list: WriteList, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", str(write_list(one_break(UNNOTICED)))]) == 1
    assert "survived     it: sh check.sh passed with the break in place" in capsys.readouterr().out


def test_failing_for_another_reason_is_not_a_catch(write_list: WriteList, capsys: pytest.CaptureFixture[str]) -> None:
    edit: str = 'file = "check.sh"\nold = "found="\nnew = "exit 7; found="'
    assert main(["run", str(write_list(one_break(edit)))]) == 1
    assert (
        "wrong reason it: sh check.sh failed with exit code 7, but never said 'FAIL limit'" in capsys.readouterr().out
    )


def test_a_check_that_fails_already_proves_nothing(
    project: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    # It fails with the very words the break expects, which a runner without a clean run counts as caught.
    (project / "limit.sh").write_text(LIMIT_SCRIPT.replace("10", "12"), encoding="utf-8", newline="\n")
    edit: str = 'file = "limit.sh"\nold = "LIMIT=12"\nnew = "LIMIT=13"'
    assert main(["run", str(write_list(one_break(edit)))]) == 2
    out, errors = capsys.readouterr()
    assert "with nothing broken" in errors
    assert "FAIL limit: 12 is over 10" in errors
    assert "caught" not in out


def test_words_the_passing_check_prints_too_are_refused(
    write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", str(write_list(one_break(RAISED, expect="limit")))]) == 1
    assert "vague        it" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        ('file = "limit.sh"\nold = "LIMIT=99"\nnew = "x"', "no longer holds the text"),
        ('file = "limit.sh"\nold = "LIMIT"\nnew = "x"', "holds the text 2 times"),
        ('file = "gone.sh"\nold = "a"\nnew = "b"', "gone.sh is gone"),
        ('file = "limit.sh"\ncreate = "x"', "exists already"),
        ('file = "gone.sh"\ndelete = true', "is not there to delete"),
    ],
)
def test_a_break_that_does_not_apply_fails_both_commands(
    write_list: WriteList, capsys: pytest.CaptureFixture[str], edit: str, said: str
) -> None:
    listed: Path = write_list(one_break(edit))
    for command in ("run", "check"):
        assert main([command, str(listed)]) == 1
        assert said in capsys.readouterr().out


def test_check_runs_nothing(write_list: WriteList, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mark: Path = tmp_path / "ran"
    assert main(["check", str(write_list(one_break(RAISED, check=f'["touch", "{mark.as_posix()}"]')))]) == 0
    assert not mark.exists()
    assert "1 of 1 breaks still apply" in capsys.readouterr().out


@pytest.mark.parametrize(
    "edit",
    [
        'file = "limit.sh"\nold = "LIMIT"\nnew = "BOUND"\nevery = true',
        'file = "limit.sh"\ndelete = true',
        'file = "extra/limit.txt"\ncreate = "12\\n"',
    ],
)
def test_every_shape_of_edit_applies(project: Path, write_list: WriteList, edit: str) -> None:
    check: str = (
        "test -f limit.sh || { echo FAIL gone; exit 1; }\n"
        "test ! -e extra || { echo FAIL extra; exit 1; }\n"
        "grep -q LIMIT limit.sh || { echo FAIL renamed; exit 1; }\n"
    )
    (project / "shape.sh").write_text(check, encoding="utf-8", newline="\n")
    listed: Path = write_list(one_break(edit, check='["sh", "shape.sh"]', expect="FAIL (gone|extra|renamed)"))
    assert main(["run", str(listed)]) == 0


def test_uncommitted_and_untracked_work_is_what_gets_checked(
    project: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "limit.sh").write_text("LIMIT=8\n. ./more.sh\n", encoding="utf-8", newline="\n")
    (project / "more.sh").write_text("echo $LIMIT\n", encoding="utf-8", newline="\n")
    git(project, "add", "limit.sh")
    listed: Path = write_list(one_break('file = "more.sh"\nold = "$LIMIT"\nnew = "1$LIMIT"'))
    before: dict[str, bytes] = snapshot(project)
    assert main(["run", str(listed)]) == 0
    assert "FAIL limit: 18 is over 10" in capsys.readouterr().out
    assert snapshot(project) == before


def test_a_file_deleted_without_staging_stays_deleted(project: Path, write_list: WriteList) -> None:
    (project / "old.txt").write_text("x", encoding="utf-8", newline="\n")
    commit_all(project)
    (project / "old.txt").unlink()
    check: str = '["sh", "-c", "test ! -e old.txt && sh check.sh"]'
    assert main(["run", str(write_list(one_break(RAISED, check=check)))]) == 0


def test_crlf_files_are_broken_in_their_own_line_ends(project: Path, write_list: WriteList) -> None:
    (project / "notes.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    check: str = """["sh", "-c", "grep -q three notes.txt || { od -c notes.txt; exit 1; }"]"""
    edit: str = 'file = "notes.txt"\nold = "two\\nthree\\n"\nnew = "four\\n"'
    listed: Path = write_list(one_break(edit, check=check, expect=r"f   o   u   r  \\\\r"))
    assert main(["run", str(listed)]) == 0


def test_git_commands_in_the_copy_see_the_history_and_cannot_touch_the_real_repository(
    project: Path, write_list: WriteList, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(project, "tag", "v1")
    (project / "commits.sh").write_text(
        "git diff --quiet v1 -- limit.sh || { echo FAIL limit changed since v1; exit 1; }\n"
        "git add -A && git -c user.name=t -c user.email=t@example.com commit -q -m planted && git tag -f v1\n"
        'test -z "$(git remote)"\n',
        encoding="utf-8", newline="\n",
    )
    listed: Path = write_list(one_break(RAISED, check='["sh", "commits.sh"]', expect="FAIL limit changed"))
    before: dict[str, bytes] = snapshot(project)
    # What a Git hook sets. Passed on, these would send the check's git commands to the real repository.
    monkeypatch.setenv("GIT_DIR", str(project / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(project / ".git" / "index"))
    assert main(["run", str(listed)]) == 0
    assert snapshot(project) == before


def test_a_linked_worktree_and_a_detached_head_work(project: Path, tmp_path: Path) -> None:
    tree: Path = tmp_path / "tree"
    git(project, "worktree", "add", "-q", "--detach", str(tree))
    listed: Path = tree / "planted-breaks.toml"
    check: str = '["sh", "-c", "git rev-parse HEAD && sh check.sh"]'
    listed.write_text(one_break(RAISED, check=check), encoding="utf-8", newline="\n")
    assert main(["run", str(listed)]) == 0


def test_a_folder_without_git_works(tmp_path: Path, scratch_home: Path) -> None:
    folder: Path = tmp_path / "plain"
    folder.mkdir()
    (folder / "size.txt").write_text("5\n", encoding="utf-8", newline="\n")
    (folder / "list.toml").write_text(
        one_break('file = "size.txt"\nold = "5"\nnew = "6"', check='["grep", "-c", "5", "size.txt"]', expect="^0$"),
        encoding="utf-8", newline="\n",
    )
    assert main(["run", str(folder / "list.toml")]) == 0
    assert (folder / "size.txt").read_text(encoding="utf-8") == "5\n"


def test_a_list_in_a_subfolder_of_a_larger_repository(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    app: Path = project / "apps" / "one"
    (app / "qa").mkdir(parents=True)
    (app / "size.txt").write_text("7\n", encoding="utf-8", newline="\n")
    listed: Path = app / "qa" / "breaks.json"
    planted: dict[str, object] = {
        "name": "too big",
        "expect": "FAIL limit",
        "edit": [{"file": "size.txt", "old": "7", "new": "70"}],
    }
    # The check reads a script two folders up, outside its own project.
    check: list[str] = ["sh", "-c", 'printf "cat %s" size.txt > limit.sh; sh ../../check.sh']
    listed.write_text(json.dumps({"root": "..", "check": check, "break": [planted]}), encoding="utf-8", newline="\n")
    assert main(["run", str(listed)]) == 0
    assert "FAIL limit: 70 is over 10" in capsys.readouterr().out


def test_ignored_folders_are_linked_or_copied_and_never_emptied(project: Path, write_list: WriteList) -> None:
    (project / ".gitignore").write_text("deps\ncache\n", encoding="utf-8", newline="\n")
    for name in ("deps", "cache"):
        (project / name).mkdir()
        (project / name / "kept.txt").write_text(name, encoding="utf-8", newline="\n")
    check: str = '["sh", "-c", "test -L deps && test ! -L cache && rm cache/kept.txt && sh check.sh"]'
    listed: Path = write_list('link = ["deps"]\ncopy = ["cache"]\n' + one_break(RAISED, check=check))
    assert main(["run", str(listed)]) == 0
    assert (project / "deps" / "kept.txt").read_text(encoding="utf-8") == "deps"
    assert (project / "cache" / "kept.txt").read_text(encoding="utf-8") == "cache"


def test_a_dependency_folder_that_is_itself_a_link(project: Path, tmp_path: Path, write_list: WriteList) -> None:
    # "deps/" ignores a folder and not a link, so Git lists the link as a new file.
    (project / ".gitignore").write_text("deps/\ncache/\nplanted-breaks.toml\n", encoding="utf-8", newline="\n")
    commit_all(project)
    for name in ("deps", "cache"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "kept.txt").write_text(name, encoding="utf-8", newline="\n")
        (project / name).symlink_to(tmp_path / name, target_is_directory=True)
    check: str = (
        """["sh", "-c", "git status --porcelain | grep -q deps && exit 9; """
        """test ! -L cache && rm cache/kept.txt && test -f deps/kept.txt && sh check.sh"]"""
    )
    listed: Path = write_list('link = ["deps"]\ncopy = ["cache"]\n' + one_break(RAISED, check=check))
    assert main(["run", str(listed)]) == 0
    assert (tmp_path / "cache" / "kept.txt").exists()


def test_a_missing_dependency_folder_is_said_so(write_list: WriteList, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", str(write_list('link = ["node_modules"]\n' + GOOD.replace("    ", "")))]) == 2
    assert "node_modules is not in" in capsys.readouterr().err


def test_a_break_through_a_link_to_a_real_file_is_refused(
    project: Path, tmp_path: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    outside: Path = tmp_path / "outside.txt"
    outside.write_text("LIMIT=10\n", encoding="utf-8", newline="\n")
    (project / "alias.txt").symlink_to(outside)
    listed: Path = write_list(one_break(RAISED.replace("limit.sh", "alias.txt")))
    assert main(["run", str(listed)]) == 1
    assert "is a link to a file outside the scratch copy" in capsys.readouterr().out
    assert outside.read_text(encoding="utf-8") == "LIMIT=10\n"


def test_setup_runs_before_both_and_a_break_that_stops_it_is_not_a_catch(
    project: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "build.sh").write_text("sh limit.sh > built.txt && grep -q '^1' built.txt\n", encoding="utf-8", newline="\n")
    (project / "built-check.sh").write_text(
        'test "$(cat built.txt)" = "$WANTED" || { echo FAIL built; exit 1; }\n', encoding="utf-8", newline="\n"
    )
    common: str = 'setup = [["sh", "build.sh"]]\nenv = { WANTED = "10" }'
    check: str = '["sh", "built-check.sh"]'
    listed: Path = write_list(one_break(RAISED, check=check, expect="FAIL built", more=common))
    assert main(["run", str(listed)]) == 0
    listed = write_list(one_break(UNNOTICED, check=check, expect="FAIL built", more=common))
    capsys.readouterr()
    assert main(["run", str(listed)]) == 1
    assert "not judged   it: the setup step sh build.sh failed with exit code 1" in capsys.readouterr().out


def test_a_break_that_hangs_is_stopped_with_everything_it_started(
    project: Path, tmp_path: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    pid_file: Path = tmp_path / "pid"
    (project / "wait.sh").write_text(
        f'{sleeper(project, pid_file)} "$(sh limit.sh)" &\ntest "$(sh limit.sh)" = 10 || wait\n', encoding="utf-8", newline="\n"
    )
    edit: str = 'file = "limit.sh"\nold = "LIMIT=10"\nnew = "LIMIT=300"'
    listed: Path = write_list(one_break(edit, check='["sh", "wait.sh"]', more="timeout = 5"))
    assert main(["run", str(listed)]) == 1
    assert "ran out of time and was stopped" in capsys.readouterr().out
    assert not _is_running(int(pid_file.read_text(encoding="utf-8")))


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows a job holds everything the check starts")
@pytest.mark.parametrize("ending", ["it hangs", "it ends"])
def test_a_program_that_left_the_group_of_the_check_is_stopped_too(
    project: Path, tmp_path: Path, write_list: WriteList, ending: str, capsys: pytest.CaptureFixture[str]
) -> None:
    pid_file: Path = tmp_path / "pid"
    # As browser drivers start a browser, so that Ctrl+C in the terminal does not reach it.
    (project / "browser.py").write_text(
        "import subprocess, sys, time\n"
        "limit = subprocess.check_output(['sh', 'limit.sh'], text=True).strip()\n"
        "if limit == '10':\n    sys.exit()\n"
        "browser = subprocess.Popen(['sleep', '300'], start_new_session=True)\n"
        f"open({str(pid_file)!r}, 'w').write(str(browser.pid))\n"
        f"time.sleep({300 if ending == 'it hangs' else 1.5})\n"
        "sys.exit('FAIL limit')\n",
        encoding="utf-8",
    )
    listed: Path = write_list(one_break(RAISED, check=f'["{sys.executable}", "browser.py"]', more="timeout = 3"))
    assert main(["run", str(listed)]) == (1 if ending == "it hangs" else 0)
    assert ("ran out of time" if ending == "it hangs" else "FAIL limit") in capsys.readouterr().out
    assert not _is_running(int(pid_file.read_text(encoding="utf-8")))


@pytest.mark.skipif(sys.platform == "win32", reason="there is no memory limit on Windows")
def test_a_break_that_eats_memory_is_stopped(
    project: Path, write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "grow.py").write_text(
        "import time\nheld = bytearray(1_000)\n"
        "held[::4096] = b'x' * len(held[::4096])\ntime.sleep(len(held) // 10**7)\n",
        encoding="utf-8", newline="\n",
    )
    edit: str = 'file = "grow.py"\nold = "1_000"\nnew = "400_000_000"'
    listed: Path = write_list(one_break(edit, check=f'["{Path(sys.executable).as_posix()}", "grow.py"]'))
    assert main(["run", str(listed), "--memory-mb", "200"]) == 1
    assert "used more memory than it may and was stopped" in capsys.readouterr().out


def test_a_missing_tool_is_said_so(write_list: WriteList, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", str(write_list(one_break(RAISED, check='["no-such-tool"]')))]) == 2
    assert "no-such-tool could not start with nothing broken" in capsys.readouterr().err


def test_breaks_for_other_systems_are_skipped_but_not_all_of_them(
    write_list: WriteList, capsys: pytest.CaptureFixture[str]
) -> None:
    other: str = "windows" if sys.platform != "win32" else "linux"
    elsewhere: str = one_break(RAISED, more=f'on = ["{other}"]')
    assert main(["run", str(write_list(GOOD.replace("    ", "") + elsewhere))]) == 0
    assert "1 caught, 0 not proven, 1 skipped" in capsys.readouterr().out
    assert main(["run", str(write_list(elsewhere))]) == 2
    assert "nothing was proven" in capsys.readouterr().err


def test_jobs_only_and_json(project: Path, write_list: WriteList, tmp_path: Path) -> None:
    rows: str = "".join(
        f'[[break]]\nname = "b{index}"\nexpect = "FAIL limit: {index} "\n'
        f'[[break.edit]]\nfile = "limit.sh"\nold = "LIMIT=10"\nnew = "LIMIT={index}"\n'
        for index in (7, 8, 9, 11, 12, 13, 14, 15)
    )
    listed: Path = write_list('check = ["sh", "check.sh"]\n' + rows)
    out: Path = tmp_path / "out" / "breaks.json"
    assert main(["run", str(listed), "--jobs", "4", "--json", str(out)]) == 1
    record: dict[str, object] = json.loads(out.read_text(encoding="utf-8"))
    outcomes: object = record["outcomes"]
    assert isinstance(outcomes, list)
    assert [item["verdict"] for item in outcomes] == ["survived"] * 3 + ["caught"] * 5
    assert record["passed"] is False
    assert main(["run", str(listed), "--only", "b12", "--only", "b15"]) == 0
    assert main(["run", str(listed), "--only", "b99"]) == 2


@pytest.mark.parametrize("sent", STOPS)
def test_an_interrupt_stops_the_check_and_leaves_nothing(
    project: Path, write_list: WriteList, scratch_home: Path, tmp_path: Path, sent: int
) -> None:
    pid_file: Path = tmp_path / "pid"
    (project / "slow.sh").write_text(
        f'test "$(sh limit.sh)" = 10 && exit 0\n{sleeper(project, pid_file)} 300\n',
        encoding="utf-8", newline="\n",
    )
    (project / "limit.sh").write_text(LIMIT_SCRIPT + "# not committed\n", encoding="utf-8", newline="\n")
    listed: Path = write_list(one_break(RAISED, check='["sh", "slow.sh"]'))
    before: dict[str, bytes] = snapshot(project)
    with subprocess.Popen(
        [sys.executable, "-m", "uppercut_planted_breaks", "run", str(listed)],
        env={**os.environ, "PYTHONPATH": str(SOURCE)},
        stderr=subprocess.PIPE,
        encoding="utf-8",
        creationflags=NEW_GROUP,
    ) as running:
        deadline: float = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        running.send_signal(sent)
        _, errors = running.communicate(timeout=30)
    assert running.returncode == 130
    assert "stopped; the scratch copies are removed" in errors
    assert not _is_running(int(pid_file.read_text(encoding="utf-8")))
    assert list(scratch_home.iterdir()) == []
    assert snapshot(project) == before


def _is_running(pid: int) -> bool:
    if sys.platform == "win32":
        listed: str = subprocess.run(
            ["tasklist", "/NH", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=True
        ).stdout
        return str(pid) in listed
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A container's first process may never collect it; a dead process waiting for that is not running.
    state: subprocess.CompletedProcess[str] = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, encoding="utf-8", check=False
    )
    return not state.stdout.strip().startswith("Z") and bool(state.stdout.strip())
