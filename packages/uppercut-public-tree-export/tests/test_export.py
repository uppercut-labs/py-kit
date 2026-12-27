from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Final

import pytest

from uppercut_public_tree_export import ConfigError, Entry, deciding_entry, parse_config

from .conftest import SETTINGS, WORD, Export, Outcome, PrivateRepository, git


def files_of(folder: Path) -> set[str]:
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file() and ".git" not in path.relative_to(folder).parts}


def test_makes_one_clean_commit_of_the_public_files(private: PrivateRepository, export: Export, out: Path) -> None:
    outcome: Outcome = export("--out", out)
    assert outcome.code == 0, outcome.err
    assert files_of(out) == {"README.md", "LICENSE", "src/clock.py", "tools/build.sh"}
    assert git(out, "log", "--all", "--format=%an <%ae>|%cn <%ce>|%B") == "Sam Example <sam@example.com>|Sam Example <sam@example.com>|Tide clock 1.0.0"
    assert git(out, "log", "-1", "--format=%ad %ct", "--date=format:%z") == "+0000 " + git(private.folder, "log", "-1", "--format=%ct")
    assert git(out, "status", "--porcelain") == ""
    assert git(out, "branch", "--show-current") == "main"
    assert git(out, "remote") == ""
    assert "4 public files" in outcome.out
    assert "4 left out" in outcome.out
    assert WORD not in outcome.out


def test_the_public_files_are_the_same_bytes_and_modes(private: PrivateRepository, export: Export, out: Path) -> None:
    # A plain `git add` would normalize the line endings and leave out what the .gitignore names.
    private.write(".gitattributes", "* text=auto\n")
    private.write(".gitignore", "*.log\n")
    git(private.folder, "add", ".gitattributes", ".gitignore")
    git(private.folder, "-c", "core.autocrlf=false", "commit", "-qm", "Rules")
    private.write("src/sample.log", "kept on purpose\n")
    blob: str = git(private.folder, "hash-object", "-w", "--no-filters", str(private.write("src/dos.txt", "one\r\ntwo\r\n")))
    git(private.folder, "update-index", "--add", "--cacheinfo", f"100644,{blob},src/dos.txt")
    git(private.folder, "add", "-f", "src/sample.log")
    git(private.folder, "update-index", "--chmod=+x", "tools/build.sh")
    git(private.folder, "commit", "-qm", "Files")
    private.write("public-tree.toml", SETTINGS.replace('"LICENSE"', '"LICENSE", ".git*"'))
    git(private.folder, "commit", "-qam", "List")
    assert export("--out", out).code == 0
    listing: str = git(out, "ls-tree", "-r", "HEAD")
    source: list[str] = git(private.folder, "ls-tree", "-r", "HEAD").splitlines()
    assert set(listing.splitlines()) <= set(source)
    assert f"100644 blob {blob}\tsrc/dos.txt" in listing
    assert "src/sample.log" in listing
    assert "100755 blob" in listing
    if os.name != "nt":
        assert (out / "tools/build.sh").stat().st_mode & 0o111


def test_the_same_commit_gives_the_same_public_commit(export: Export, out: Path, tmp_path: Path) -> None:
    export("--out", out)
    export("--out", tmp_path / "again")
    assert git(out, "rev-parse", "HEAD") == git(tmp_path / "again", "rev-parse", "HEAD")


def test_a_file_in_neither_list_stops_the_export(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("NEW-PLAN.md", "secret plan\n")
    private.write("media/a.txt", "a\n")
    private.commit()
    outcome: Outcome = export("--out", out)
    assert outcome.code == 1
    assert "NEW-PLAN.md is in neither list" in outcome.err
    assert "media/a.txt is in neither list" in outcome.err
    assert not out.exists()


def test_a_finding_leaves_nothing_behind(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("src/clock.py", f"# ask {WORD}\n")
    private.commit()
    outcome: Outcome = export("--out", out)
    assert outcome.code == 1
    assert "src/clock.py:1" in outcome.err
    assert WORD not in outcome.err
    assert sorted(path.name for path in out.parent.iterdir()) == ["private", "words.txt"]


def test_the_message_and_the_author_are_scanned_too(export: Export, out: Path) -> None:
    assert "commit " in export("--out", out, "--message", f"For {WORD}").err
    assert export("--out", out, "--message", "Tide clock\n\nCo-Authored-By: Someone <someone@example.com>").code == 1
    assert not out.exists()


def test_it_reads_the_commit_and_not_the_folder(private: PrivateRepository, export: Export, out: Path) -> None:
    first: str = git(private.folder, "rev-parse", "HEAD")
    private.write("README.md", "# Changed\n")
    private.commit()
    private.write("README.md", "# Not committed\n")
    private.write("src/untracked.py", "x\n")
    assert export("--out", out, "--commit", first).code == 0
    assert (out / "README.md").read_text(encoding="utf-8") == "# Tide clock\n"
    assert not (out / "src/untracked.py").exists()


def test_the_overlay_replaces_and_adds_files(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("release/public/README.md", "# Tide clock, the public one\n")
    private.write("release/public/.github/FUNDING.yml", "custom: []\n")
    private.write("public-tree.toml", 'overlay = "release/public"\n' + SETTINGS)
    private.commit()
    outcome: Outcome = export("--out", out)
    assert outcome.code == 0, outcome.err
    assert (out / "README.md").read_text(encoding="utf-8") == "# Tide clock, the public one\n"
    assert (out / ".github/FUNDING.yml").is_file()
    assert not (out / "release").exists()
    assert "from the overlay: README.md" in outcome.out


def test_replacements_change_text_and_are_reported(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("src/clock.py", f"NAME = '{WORD}'\nAGAIN = '{WORD}'\n")
    private.write("src/data.bin", b"\0\1fine")
    private.write(
        "public-tree.toml",
        SETTINGS + f"\n[[replace]]\nfind = '(NAME|AGAIN) = .{WORD}.'\nwith = '\\1 = 1'\nfiles = 'src/*'\n\n[[replace]]\nfind = 'never there'\nwith = ''\n",
    )
    private.commit()
    outcome: Outcome = export("--out", out)
    assert outcome.code == 0, outcome.err
    assert (out / "src/clock.py").read_text(encoding="utf-8") == "NAME = 1\nAGAIN = 1\n"
    assert "replaced: src/clock.py (2)" in outcome.out
    assert "note: [[replace]] number 2 changed nothing" in outcome.out


def test_links_submodules_and_lfs_pointers_are_refused(private: PrivateRepository, export: Export) -> None:
    (private.folder / "src/link").symlink_to("../notes/ideas.md")
    private.write("src/big.psd", "version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n")
    private.commit()
    outcome: Outcome = export("--check")
    assert "src/link is a link" in outcome.err
    (private.folder / "src/link").unlink()
    private.commit()
    assert "src/big.psd is a Git LFS pointer" in export("--check").err
    git(private.folder, "rm", "-q", "src/big.psd")
    git(private.folder, "update-index", "--add", "--cacheinfo", f"160000,{git(private.folder, 'rev-parse', 'HEAD')},src/module")
    git(private.folder, "commit", "-qm", "Module")
    assert "src/module is a submodule" in export("--check").err


def test_onto_adds_one_commit_to_the_public_history(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    export("--out", out)
    first: str = git(out, "rev-parse", "HEAD")
    private.write("src/clock.py", "print('tock')\n")
    (private.folder / "LICENSE").unlink()
    private.commit()
    second: Path = tmp_path / "second"
    outcome: Outcome = export("--out", second, "--onto", out, "--message", "Tide clock 1.1.0")
    assert outcome.code == 0, outcome.err
    assert git(second, "log", "--format=%s") == "Tide clock 1.1.0\nTide clock 1.0.0"
    assert git(second, "rev-parse", "HEAD~1") == first
    assert files_of(second) == {"README.md", "src/clock.py", "tools/build.sh"}
    assert git(second, "status", "--porcelain") == ""
    outcome = export("--out", tmp_path / "third", "--onto", second)
    assert outcome.code == 1
    assert "nothing changed" in outcome.err


def public_clone(export: Export, first: Path, folder: Path) -> Path:
    """A first export that was pushed, and a clone of where it went."""
    assert export("--out", first).code == 0
    remote: Path = folder / "remote.git"
    git(folder, "clone", "-q", "--bare", str(first), str(remote))
    git(folder, "clone", "-q", str(remote), "clone")
    return folder / "clone"


def commit_by_hand(clone: Path, name: str, text: str) -> None:
    (clone / name).write_text(text, encoding="utf-8")
    git(clone, "add", name)
    git(clone, "-c", "user.name=Sam Example", "-c", "user.email=sam@example.com", "commit", "-q", "-m", f"Add {name}")


def test_onto_stops_at_commits_that_were_never_pushed(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    clone: Path = public_clone(export, out, tmp_path)
    private.write("src/clock.py", "print('tock')\n")
    private.commit()
    commit_by_hand(clone, "plan.txt", "the plan\n")
    outcome: Outcome = export("--out", tmp_path / "second", "--onto", clone)
    assert outcome.code == 1
    assert "holds commits that its remote does not have" in outcome.err
    assert "Add plan.txt" in outcome.err
    assert not (tmp_path / "second").exists()
    git(clone, "push", "-q", "origin", "main")
    outcome = export("--out", tmp_path / "second", "--onto", clone)
    assert outcome.code == 0, outcome.err


def test_onto_finds_the_remote_of_a_main_without_an_upstream(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    clone: Path = public_clone(export, out, tmp_path)
    private.write("src/clock.py", "print('tock')\n")
    private.commit()
    git(clone, "branch", "-q", "--unset-upstream")
    assert export("--check", "--onto", clone).code == 0
    git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    outcome: Outcome = export("--check", "--onto", clone)
    assert outcome.code == 2
    assert "run git fetch there" in outcome.err
    git(clone, "remote", "add", "other", str(out))
    outcome = export("--check", "--onto", clone)
    assert outcome.code == 2
    assert "has several remotes" in outcome.err


def test_onto_scans_the_whole_history_of_a_clone_without_a_remote(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    export("--out", out)
    private.write("src/clock.py", "print('tock')\n")
    private.commit()
    commit_by_hand(out, "plan.txt", f"{WORD}\n")
    outcome: Outcome = export("--out", tmp_path / "second", "--onto", out)
    assert outcome.code == 1
    assert "plan.txt:1" in outcome.err


def test_onto_leaves_tags_and_other_branches_of_the_clone_behind(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    clone: Path = public_clone(export, out, tmp_path)
    private.write("src/clock.py", "print('tock')\n")
    private.commit()
    git(clone, "checkout", "-q", "-b", "draft")
    commit_by_hand(clone, "plan.txt", f"{WORD}\n")
    git(clone, "tag", "draft-1")
    draft: str = git(clone, "rev-parse", "HEAD")
    git(clone, "checkout", "-q", "main")
    second: Path = tmp_path / "second"
    outcome: Outcome = export("--out", second, "--onto", clone)
    assert outcome.code == 0, outcome.err
    assert git(second, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
    assert draft not in git(second, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)")


def test_a_receipt_that_cannot_be_written_leaves_no_copy(export: Export, out: Path, tmp_path: Path) -> None:
    outcome: Outcome = export("--out", out, "--receipt", tmp_path)
    assert outcome.code == 2
    assert "is a folder" in outcome.err
    assert not out.exists()
    full: Path = Path("/dev/full")
    if not full.exists():
        return
    outcome = export("--out", out, "--receipt", full)
    assert outcome.code == 2
    assert "the receipt cannot be written" in outcome.err
    assert not out.exists()


def test_without_a_commit_table_it_makes_a_plain_folder(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("public-tree.toml", SETTINGS.split("[commit]")[0])
    private.commit()
    assert export("--out", out).code == 0
    assert not (out / ".git").exists()
    private.write("src/clock.py", f"{WORD}\n")
    private.commit()
    assert export("--check").code == 1


def test_a_project_check_runs_in_a_copy_and_can_stop_the_export(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("src/check.py", "import pathlib, sys\npathlib.Path('left-by-check').write_text('x')\nsys.exit(pathlib.Path('notes').exists())\n")
    private.write("public-tree.toml", f"checks = [\"'{Path(sys.executable).as_posix()}' src/check.py\"]\n" + SETTINGS)
    private.commit()
    assert export("--out", out).code == 0
    assert not (out / "left-by-check").exists()
    private.write("src/check.py", "print('the version is missing')\nraise SystemExit(3)\n")
    private.commit()
    outcome: Outcome = export("--check")
    assert outcome.code == 1
    assert "failed with status 3" in outcome.err
    assert "the version is missing" in outcome.err


@pytest.mark.skipif(os.name == "nt", reason="Windows starts programs, not scripts by their first line")
def test_a_check_can_be_a_script_of_the_public_tree(private: PrivateRepository, export: Export) -> None:
    private.write("public-tree.toml", 'checks = ["./tools/build.sh"]\n' + SETTINGS)
    private.write("tools/build.sh", "#!/bin/sh\necho checked && exit 4\n")
    private.commit()
    (private.folder / "tools/build.sh").unlink()
    assert "failed with status 4" in export("--check").err


def test_check_keeps_nothing(export: Export, out: Path) -> None:
    outcome: Outcome = export("--check")
    assert outcome.code == 0
    assert "kept nothing" in outcome.out
    assert not out.exists()


def test_a_receipt_names_everything_and_stays_outside(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    receipt: Path = tmp_path / "receipt.json"
    assert export("--out", out, "--receipt", out / "receipt.json").code == 2
    assert export("--out", out, "--receipt", receipt).code == 0
    record: dict[str, object] = json.loads(receipt.read_text(encoding="utf-8"))
    assert record["source_commit"] == git(private.folder, "rev-parse", "HEAD")
    assert record["public_commit"] == git(out, "rev-parse", "HEAD")
    assert record["internal_files"] == {
        "notes/": ["notes/ideas.md"],
        "public-tree.toml": ["public-tree.toml"],
        "src/private/": ["src/private/plan.py"],
        "tools/": ["tools/deploy.py"],
    }


def test_the_destination_must_be_new_and_outside(private: PrivateRepository, export: Export, out: Path) -> None:
    assert export("--out", private.folder / "public").code == 2
    assert export("--out", "../private/public", cwd=private.folder / "src").code == 2
    out.mkdir()
    (out / "mine.txt").write_text("keep\n", encoding="utf-8")
    assert export("--out", out).code == 2
    assert (out / "mine.txt").read_text(encoding="utf-8") == "keep\n"
    (out / "mine.txt").unlink()
    assert export("--out", out).code == 0


def test_a_missing_word_list_stops_it_unless_the_settings_say_so(private: PrivateRepository, export: Export) -> None:
    outcome: Outcome = export("--check", env={"PUBLISH_SCAN_WORDS": ""})
    assert outcome.code == 2
    assert "no private word list" in outcome.err
    private.write("public-tree.toml", SETTINGS + "\n[scan]\nwords = false\n")
    private.commit()
    assert export("--check", env={"PUBLISH_SCAN_WORDS": ""}).code == 0


def test_settings_can_be_tried_from_disk_before_they_are_committed(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("public-tree.toml", SETTINGS.replace('"src/", ', '"src/clock.py", ').replace('"src/private/"', '"src/"'))
    assert export("--out", out, "--config", "public-tree.toml").code == 0
    assert "public-tree.toml" not in files_of(out)


def test_the_committed_settings_stay_internal_when_others_are_tried(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    other: Path = tmp_path / "other.toml"
    other.write_text('public = ["*"]\ninternal = ["notes/", "src/private/", "tools/"]\n', encoding="utf-8")
    outcome: Outcome = export("--out", out, "--config", other)
    assert outcome.code == 0, outcome.err
    assert files_of(out) == {"README.md", "LICENSE", "src/clock.py"}
    assert "left out: public-tree.toml" in outcome.out


def test_an_internal_pattern_that_lost_is_pointed_out(private: PrivateRepository, export: Export) -> None:
    private.write("src/prod.env", "MODE=slow\n")
    private.write("public-tree.toml", SETTINGS.replace('"src/private/"', '"src/private/", "*.env"'))
    private.commit()
    assert "internal entry *.env matches 1 public files, such as src/prod.env" in export("--check").out


def test_a_receipt_that_cannot_be_written_stops_it_before_the_copy(export: Export, out: Path, tmp_path: Path) -> None:
    assert export("--out", out, "--receipt", tmp_path / "gone/receipt.json").code == 2
    assert not out.exists()


def test_settings_of_this_machine_leave_no_trace(private: PrivateRepository, export: Export, out: Path, tmp_path: Path) -> None:
    template: Path = tmp_path / "template"
    (template / "hooks").mkdir(parents=True)
    (template / "description").write_text(WORD, encoding="utf-8")
    settings: Path = tmp_path / "gitconfig"
    settings.write_text(
        f"[user]\nname = {WORD}\nemail = {WORD}@tidewick.io\n[commit]\ngpgSign = true\n[init]\ntemplateDir = {template.as_posix()}\ndefaultObjectFormat = sha256\n[core]\nautocrlf = true\n",
        encoding="utf-8",
    )
    outcome: Outcome = export("--out", out, env={"GIT_CONFIG_GLOBAL": str(settings), "GIT_AUTHOR_NAME": WORD, "GIT_AUTHOR_DATE": "2001-01-01T00:00:00+0300"})
    assert outcome.code == 0, outcome.err
    assert WORD not in git(out, "cat-file", "commit", "HEAD")
    assert not (out / ".git/description").exists()
    assert len(git(out, "rev-parse", "HEAD")) == 40


def test_it_works_inside_a_git_hook(private: PrivateRepository, export: Export, out: Path) -> None:
    hook: dict[str, str] = {"GIT_DIR": str(private.folder / ".git"), "GIT_INDEX_FILE": str(private.folder / ".git/index")}
    assert export("--out", out, env=hook).code == 0
    assert git(out, "rev-list", "--count", "--all") == "1"
    assert git(private.folder, "rev-list", "--count", "--all") == "1"


@pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks is not installed")
def test_gitleaks_can_be_part_of_it(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write("public-tree.toml", SETTINGS + '\n[scan]\npresets = ["emails"]\ngitleaks = true\n')
    private.commit()
    assert export("--out", out).code == 0
    private.write("src/clock.py", "token = 'gh" + "p_aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3gH5'\n")
    private.commit()
    assert "gitleaks: github-pat" in export("--check").err


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file names")
def test_file_names_with_quotes_spaces_and_accents(private: PrivateRepository, export: Export, out: Path) -> None:
    private.write('src/a "quoted" d\u00f6c.txt', "x\n")
    private.write("src/back\\slash.txt", "x\n")
    private.commit()
    assert export("--out", out).code == 0
    assert 'src/a "quoted" d\u00f6c.txt' in files_of(out)
    assert git(out, "status", "--porcelain") == ""


# The lists

LISTS: Final[list[Entry]] = [
    Entry("src/", True),
    Entry("src/private/", False),
    Entry("src/private/ok.md", True),
    Entry("tools/", False),
    Entry("tools/*.sh", True),
    Entry("both/*.md", True),
    Entry("both/*.txt", True),
    Entry("both/*", False),
]


@pytest.mark.parametrize(
    ("path", "public"),
    [
        ("src/a.py", True),
        ("src/private/a.py", False),
        ("src/private/ok.md", True),
        ("tools/a.py", False),
        ("tools/a.sh", True),
        ("both/a.md", False),
        ("srcs/a.py", None),
        ("other", None),
    ],
)
def test_the_longest_fixed_start_decides_and_a_tie_stays_internal(path: str, public: bool | None) -> None:
    entry: Entry | None = deciding_entry(LISTS, path)
    assert (entry.public if entry else None) is public


def test_a_folder_without_its_slash_is_pointed_out(private: PrivateRepository, export: Export) -> None:
    private.write("public-tree.toml", SETTINGS.replace('"notes/"', '"notes"'))
    private.commit()
    assert "notes is a folder; write notes/" in export("--check").err


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("public = [", "not valid TOML"),
        ("public = []", "public list is empty"),
        ('public = ["a"]\nintenal = ["b"]', "intenal"),
        ('public = ["a"]\ninternal = ["a"]', "listed twice"),
        ('public = ["../a"]', "from the top"),
        ('public = ["a"]\n[commit]\nname = "A"\nemail = "a@example.com"', "message"),
        ('public = ["a"]\n[commit]\nname = "A <b>"\nemail = "a@example.com"\nmessage = "m"', "plain name"),
        ('public = ["a"]\n[[replace]]\nfind = "("\nwith = ""', "not a valid regular expression"),
        ('public = ["a"]\n[scan]\nwords = true', "words in"),
    ],
)
def test_wrong_settings_are_refused(text: str, problem: str) -> None:
    with pytest.raises(ConfigError, match=problem):
        parse_config(text)
