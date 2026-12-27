"""Scratch copies of a project. Everything is broken and run in one of these, never in the real folder."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

if sys.platform == "win32":
    import _winapi

PREFIX: Final[str] = "planted-breaks-"


class ScratchError(Exception):
    """The project cannot be copied as asked."""


@dataclass(frozen=True)
class Project:
    """A real project, only ever read."""

    root: Path
    # The Git repository that holds root, or None. All of it is copied, so a check that reads ../shared still works.
    repository: Path | None
    link: tuple[str, ...] = ()
    copy: tuple[str, ...] = ()


def find_project(root: Path, link: tuple[str, ...] = (), copy: tuple[str, ...] = ()) -> Project:
    """Describes the project at root, or raises ScratchError when a folder to link or copy is not there."""
    real_root: Path = root.resolve()
    for name in (*link, *copy):
        if not (real_root / name).exists():
            raise ScratchError(f"{name} is not in {real_root}; install or build it first")
    found: subprocess.CompletedProcess[bytes] = _git(real_root, "rev-parse", "--show-toplevel")
    repository: Path | None = Path(os.fsdecode(found.stdout).rstrip("\n")).resolve() if found.returncode == 0 else None
    return Project(real_root, repository, link, copy)


@contextmanager
def scratch_copy(project: Project) -> Iterator[Path]:
    """Yields the project's folder inside a fresh copy, and removes the copy however the block ends."""
    # Removing it removes a link itself and never what it points at.
    with tempfile.TemporaryDirectory(prefix=PREFIX, ignore_cleanup_errors=True) as scratch:
        holder: Path = Path(scratch).resolve()
        top: Path = project.repository or project.root
        # The folder keeps its name, because some checks print it or build a name from it.
        copied_top: Path = holder / (top.name or "project")
        copied_top.mkdir()
        if project.repository is None:
            _copy_plain_folder(project, copied_top)
        else:
            _copy_repository(project.repository, copied_top)
        folder: Path = copied_top / project.root.relative_to(top)
        folder.mkdir(parents=True, exist_ok=True)
        for name in (*project.copy, *project.link):
            _make_way(folder / name)
        for name in project.copy:
            # Resolved, because a copy of a link would still lead to the real folder.
            copy_into((project.root / name).resolve(), folder / name)
        for name in project.link:
            _link(project.root / name, folder / name)
        if project.repository is not None and project.link:
            _hide_from_git(copied_top, [folder / name for name in project.link])
        yield folder


def project_files(project: Project) -> list[str]:
    """Every file under the project's root that Git tracks or would add, relative to root and sorted, without linked folders."""
    if project.repository is None:
        found: list[str] = sorted(path.relative_to(project.root).as_posix() for path in project.root.rglob("*"))
    else:
        found = _listed_files(project.root)
    linked: tuple[Path, ...] = tuple(project.root / name for name in project.link)
    return [
        name
        for name in found
        # A linked folder is the real one, so nothing in it is the copy's to change.
        if (project.root / name).is_file() and not any((project.root / name).is_relative_to(link) for link in linked)
    ]


def leads_outside(folder: Path, name: str) -> bool:
    """Whether a path in the scratch copy is, or goes through, a link to a real file."""
    return not (folder / name).resolve().is_relative_to(folder.resolve())


def clean_environment(extra: tuple[tuple[str, str], ...] = ()) -> dict[str, str]:
    """This process's environment without Git's own variables.

    Inside a Git hook GIT_DIR and GIT_INDEX_FILE name the real repository, and a git command run in the copy
    would change that one.
    """
    kept: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    kept.update(extra)
    return kept


def _copy_plain_folder(project: Project, target: Path) -> None:
    given: set[Path] = {project.root / name for name in (*project.link, *project.copy)}

    def skipped(folder: str, names: list[str]) -> set[str]:
        return {name for name in names if Path(folder) / name in given}

    shutil.copytree(project.root, target, symlinks=True, ignore=skipped, dirs_exist_ok=True)


def _copy_repository(repository: Path, target: Path) -> None:
    for name in _listed_files(repository):
        source: Path = repository / name
        # Git lists a file that was deleted without being staged. The copy matches the folder, not the index.
        if source.is_symlink() or source.exists():
            copy_into(source, target / name)
    _copy_history(repository, target)


def _copy_history(repository: Path, target: Path) -> None:
    """Gives the copy its own .git with the same commit, branches and index.

    Objects are read from the real repository and never written there. There is no remote, so nothing run in the
    copy can push.
    """
    common: Path = (repository / _git_text(repository, "rev-parse", "--git-common-dir")).resolve()
    index: Path = repository / _git_text(repository, "rev-parse", "--git-path", "index")
    object_format: str = _git_text(repository, "rev-parse", "--show-object-format")
    _git_text(target, "init", "-q", f"--object-format={object_format}", ".")
    own: Path = target / ".git"
    (own / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (own / "objects" / "info" / "alternates").write_bytes(os.fsencode(common / "objects") + b"\n")
    if (common / "shallow").exists():
        shutil.copy2(common / "shallow", own / "shallow")
    head: str = _git_text(repository, "rev-parse", "--verify", "-q", "HEAD", allow_failure=True)
    if head:
        refs: str = _git_text(repository, "for-each-ref", "--format=create %(refname) %(objectname)")
        subprocess.run(
            ["git", "update-ref", "--stdin"],
            cwd=target,
            env=clean_environment(),
            input=(refs + "\n").encode("utf-8"),
            check=True,
        )
    branch: str = _git_text(repository, "symbolic-ref", "-q", "HEAD", allow_failure=True)
    if branch:
        _git_text(target, "symbolic-ref", "HEAD", branch)
    elif head:
        _git_text(target, "update-ref", "--no-deref", "HEAD", head)
    if index.exists():
        shutil.copy2(index, own / "index")


def _link(real: Path, target: Path) -> None:
    if sys.platform == "win32" and real.is_dir():
        # A junction needs no special right, and a symbolic link does.
        _winapi.CreateJunction(str(real.resolve()), str(target))
    else:
        target.symlink_to(real, target_is_directory=real.is_dir())


def _make_way(target: Path) -> None:
    """Removes what the file list already brought: part of the folder, or a link the ignore file does not match."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def _hide_from_git(top: Path, links: list[Path]) -> None:
    # A rule such as node_modules/ matches a folder and not a link, so the check's own git commands would list it.
    rules: str = "".join(f"/{link.relative_to(top).as_posix()}\n" for link in links)
    exclude: Path = top / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text(rules, encoding="utf-8")


def copy_into(source: Path, target: Path) -> None:
    """Copies a file, a link as a link, or a whole folder."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir() and not source.is_symlink():
        # A folder in the list is a submodule. Its .git is a pointer into the real repository, so it stays behind.
        shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    else:
        shutil.copy2(source, target, follow_symlinks=False)


def _listed_files(folder: Path) -> list[str]:
    listed: subprocess.CompletedProcess[bytes] = _git(
        folder, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    )
    if listed.returncode != 0:
        raise ScratchError(f"git ls-files failed in {folder}: {os.fsdecode(listed.stderr).strip()}")
    return sorted({os.fsdecode(name) for name in listed.stdout.split(b"\0") if name})


def _git(folder: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", *arguments], cwd=folder, env=clean_environment(), capture_output=True, check=False
        )
    except FileNotFoundError:
        # Without Git the project is a plain folder, and is copied whole.
        return subprocess.CompletedProcess(["git", *arguments], 127, b"", b"git is not installed")


def _git_text(folder: Path, *arguments: str, allow_failure: bool = False) -> str:
    done: subprocess.CompletedProcess[bytes] = _git(folder, *arguments)
    if done.returncode != 0 and not allow_failure:
        raise ScratchError(f"git {' '.join(arguments)} failed in {folder}: {os.fsdecode(done.stderr).strip()}")
    return os.fsdecode(done.stdout).strip()
