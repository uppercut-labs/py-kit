"""What each target looks at, starting with the places a scan of text diffs misses."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

import pytest

from .conftest import WORD, Outcome, Project, Scan

BINARY: Final[bytes] = b"\x00\x01\x02" * 40 + WORD.encode() + b"\x00\xff" * 40


def test_a_clean_tree_passes(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "nothing here\n")
    outcome: Outcome = scan("--words", words)
    assert (outcome.code, outcome.out) == (0, "publish-scan: clean (looked at 1 file)\n")


def test_finds_a_word_inside_a_binary_file(project: Project, scan: Scan, words: Path) -> None:
    project.commit("logo.bin", BINARY)
    for target in ("--tree", "--history"):
        outcome: Outcome = scan(target, "--words", words)
        assert outcome.code == 1
        assert "logo.bin" in outcome.out


def test_one_released_file(project: Project, scan: Scan, words: Path) -> None:
    script: Path = project.write("tool", "echo fine\n")
    outcome: Outcome = scan("--file", script, "--words", words)
    assert (outcome.code, outcome.out) == (0, "publish-scan: clean (looked at 1 file)\n")
    project.write("tool", f"echo fine\necho {WORD}\n")
    assert "tool:2: private-word" in scan("--file", script, "--words", words).out
    project.write("tool", "")
    assert scan("--file", script, "--words", words).code == 2


def test_finds_text_added_while_resolving_a_merge(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "start\n")
    project.git("checkout", "-q", "-b", "side")
    project.commit("a.txt", "side\n")
    project.git("checkout", "-q", "main")
    project.commit("a.txt", "main\n")
    subprocess.run(["git", "merge", "-q", "side"], cwd=project.folder, capture_output=True, check=False)
    merge: str = project.commit("a.txt", f"both\n{WORD}\n", "Merge side")
    project.commit("a.txt", "both\n", "Tidy up")
    outcome: Outcome = scan("--history", "--words", words)
    assert outcome.code == 1
    assert f"a.txt:2 (commit {merge[:10]}): private-word" in outcome.out
    assert scan("--tree", "--words", words).code == 0


def test_finds_a_word_in_a_file_over_two_megabytes(project: Project, scan: Scan, words: Path) -> None:
    project.commit("data.csv", "0123456789\n" * 200_000 + WORD + "\n")
    for target in ("--tree", "--history"):
        outcome: Outcome = scan(target, "--words", words)
        assert outcome.code == 1
        assert "data.csv:200001" in outcome.out


def test_finds_a_word_where_two_windows_of_a_large_binary_meet(project: Project, scan: Scan, words: Path) -> None:
    project.write("image.raw", b"\0" * ((1 << 24) - 5) + WORD.encode() + b"\0" * 100)
    assert scan("--tree", "--words", words).code == 1


def test_history_holds_what_a_later_commit_removed(project: Project, scan: Scan, words: Path) -> None:
    first: str = project.commit("a.txt", f"one\n{WORD}\n")
    project.commit("a.txt", "one\n")
    outcome: Outcome = scan("--history", "--words", words)
    assert outcome.out.splitlines()[0] == f"a.txt:2 (commit {first[:10]}): private-word: line 2 of the word list"


def test_escapes_do_not_move_the_line_numbers(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "a%20b%20c%20d&#47;\n" * 50 + f"see {WORD}\n" + "short\n" * 9 + "quill%66eather\n")
    for target in ("--tree", "--history"):
        places: list[str] = [line.split(":")[1].split(" ")[0] for line in scan(target, "--words", words).out.splitlines()[:-1]]
        assert places == ["51", "61"]


def test_a_line_that_stays_for_many_commits_is_reported_once(project: Project, scan: Scan, words: Path) -> None:
    for number in range(4):
        project.commit("a.txt", f"{WORD}\n" + "line\n" * number)
    assert "1 found" in scan("--history", "--words", words).out


def test_an_allowed_file_does_not_hide_the_same_line_elsewhere(project: Project, scan: Scan, words: Path, tmp_path: Path) -> None:
    project.commit("a/notes.txt", f"{WORD}\n")
    project.commit("b/notes.txt", f"{WORD}\n")
    allow: Path = tmp_path / "allow.txt"
    allow.write_text("private-word a/*  # quoted on purpose\n", encoding="utf-8")
    outcome: Outcome = scan("--history", "--words", words, "--allow", allow)
    assert outcome.code == 1
    assert "b/notes.txt:1" in outcome.out
    assert "a/notes.txt" not in outcome.out
    assert "1 allowed" in outcome.out


def test_history_looks_at_messages_authors_tags_and_branch_names(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n", f"First\n\nFor {WORD}")
    assert "commit " in scan("--history", "--words", words).out
    project.git("commit", "-q", "--amend", "-m", "First", "--author", f"{WORD} <sam@example.com>")
    assert "in the author, committer or tag lines" in scan("--history", "--words", words).out
    project.git("commit", "-q", "--amend", "-m", "First", "--author", "Sam <sam@example.com>")
    assert scan("--history", "--words", words).code == 0
    project.git("tag", "-a", "v1", "-m", f"For {WORD}")
    assert "tag v1:1" in scan("--history", "--words", words).out
    project.git("tag", "-d", "v1")
    project.git("branch", f"for-{WORD}")
    outcome: Outcome = scan("--history", "--words", words)
    assert outcome.code == 1
    assert "refs/heads/for-***" in outcome.out


def test_history_leaves_out_the_stash(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n")
    project.write("a.txt", f"{WORD}\n")
    project.git("stash")
    assert scan("--history", "--words", words).code == 0


def test_a_replaced_object_does_not_hide_the_real_one(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", f"{WORD}\n")
    clean: str = project.git("hash-object", "-w", "--stdin", stdin="fine\n")
    project.git("replace", project.git("rev-parse", "HEAD:a.txt"), clean)
    assert scan("--history", "--words", words).code == 1


def test_a_shallow_clone_cannot_answer_for_its_history(project: Project, scan: Scan, words: Path, tmp_path: Path) -> None:
    project.commit("a.txt", f"{WORD}\n")
    project.commit("a.txt", "clean\n")
    project.commit("a.txt", "still clean\n")
    shallow: Path = tmp_path / "shallow"
    project.git("clone", "-q", "--depth", "2", project.folder.as_uri(), str(shallow))
    outcome: Outcome = scan("--history", "--words", words, cwd=shallow)
    assert outcome.code == 2
    assert "shallow clone" in outcome.err
    assert scan("--range", "HEAD~1..HEAD", "--words", words, cwd=shallow).code == 0


def test_a_range_looks_only_at_its_own_commits(project: Project, scan: Scan, words: Path) -> None:
    project.commit("old.txt", f"{WORD}\n")
    project.commit("new.txt", "fine\n")
    outcome: Outcome = scan("--range", "HEAD~1..HEAD", "--words", words)
    assert (outcome.code, outcome.out) == (0, "publish-scan: clean (looked at 1 file, 1 commit)\n")
    project.commit("new.txt", f"{WORD}\n")
    assert scan("--range", "HEAD ^HEAD~2", "--words", words).code == 1


def test_staged_looks_at_the_index_and_not_at_the_disk(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n")
    project.write("a.txt", f"{WORD}\n")
    project.git("add", "a.txt")
    project.write("a.txt", "taken out again, and not staged\n")
    outcome: Outcome = scan("--staged", "--words", words)
    assert outcome.code == 1
    assert "a.txt:1" in outcome.out
    project.git("add", "a.txt")
    assert scan("--staged", "--words", words).code == 0


def test_staged_works_before_the_first_commit(project: Project, scan: Scan, words: Path) -> None:
    project.write("a.txt", f"{WORD}\n")
    project.git("add", "a.txt")
    assert scan("--staged", "--words", words).code == 1


def test_the_tree_is_what_git_would_publish(project: Project, scan: Scan, words: Path) -> None:
    project.commit(".gitignore", "local/\n")
    project.write("local/notes.txt", f"{WORD}\n")
    assert scan("--tree", "--words", words).code == 0
    assert scan("--folder", ".", "--words", words).code == 1
    project.write("new.txt", f"{WORD}\n")
    assert "new.txt:1" in scan("--tree", "--words", words).out


def test_a_tracked_file_deleted_on_disk_is_still_looked_at(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", f"{WORD}\n")
    project.commit("b.txt", "fine\n")
    (project.folder / "a.txt").unlink()
    assert "a.txt:1" in scan("--tree", "--words", words).out


def test_a_link_is_looked_at_as_its_target_text(project: Project, scan: Scan, words: Path) -> None:
    (project.folder / "link").symlink_to(f"/srv/{WORD}/notes")
    project.git("add", "-A")
    assert "link:1" in scan("--tree", "--words", words).out
    assert "link:1" in scan("--folder", ".", "--words", words).out


def test_a_commit_message_is_read_the_way_git_keeps_it(project: Project, scan: Scan, words: Path, tmp_path: Path) -> None:
    message: Path = tmp_path / "COMMIT_EDITMSG"
    scissors: str = "# ------------------------ >8 ------------------------"
    message.write_text(f"Add a file\n\n# On branch {WORD}\n{scissors}\n+{WORD}\n", encoding="utf-8")
    assert scan("--message", message, "--words", words).code == 0
    message.write_text(f"Add a file\n\nFor {WORD}\n", encoding="utf-8")
    outcome: Outcome = scan("--message", message, "--words", words)
    assert outcome.code == 1
    assert "commit message:3" in outcome.out


@pytest.mark.parametrize(
    "arguments",
    [("--tree",), ("--history",), ("--staged",), ("--folder", "dist"), ("--folder", "missing"), ("--range", "main..main"), ("--range", "nowhere..main")],
)
def test_a_run_that_examined_nothing_fails(project: Project, scan: Scan, words: Path, arguments: tuple[str, ...]) -> None:
    (project.folder / "dist").mkdir()
    outcome: Outcome = scan(*arguments, "--words", words)
    assert outcome.code == 2
    assert outcome.out == ""
    assert outcome.err.startswith("publish-scan: ")


def test_allow_empty_lets_a_hook_pass_and_does_not_call_it_clean(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n")
    outcome: Outcome = scan("--staged", "--allow-empty", "--words", words)
    assert outcome.code == 0
    assert "clean" not in outcome.out


def test_skipped_files_are_counted_and_skipping_everything_fails(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", f"{WORD}\n")
    project.commit("b.txt", "fine\n")
    outcome: Outcome = scan("--tree", "--words", words, "--skip", "a.txt")
    assert outcome.code == 0
    assert "1 skipped" in outcome.out
    assert scan("--tree", "--words", words, "--skip", "*").code == 2


def test_file_names_that_are_not_ascii_and_have_spaces(project: Project, scan: Scan, words: Path) -> None:
    project.commit("d\u00f6cs/two words.txt", f"{WORD}\n")
    for target in ("--tree", "--history"):
        assert "d\u00f6cs/two words.txt:1" in scan(target, "--words", words).out


def test_a_hook_can_scan_another_repository(project: Project, scan: Scan, words: Path, tmp_path: Path) -> None:
    project.commit("a.txt", "fine\n")
    other: Project = Project(tmp_path / "other")
    other.commit("b.txt", f"{WORD}\n")
    hook: dict[str, str] = {"GIT_DIR": str(project.folder / ".git"), "GIT_INDEX_FILE": str(project.folder / ".git/index")}
    assert "b.txt:1" in scan("--tree", other.folder, "--words", words, env=hook).out
    assert "b.txt:1" in scan("--history", "--repo", other.folder, "--words", words, env=hook).out
