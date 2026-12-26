"""The repository being checked, and a clean checkout of one of its commits."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

if sys.platform == "win32":
    import _winapi


class GateError(Exception):
    """The gate could not run, which is never the same as having passed."""


def _run_git(folder: Path, arguments: Sequence[str], stdin: str, environment: Mapping[str, str] | None) -> subprocess.CompletedProcess[str]:
    """Run git on bytes: in text mode, Windows would put a carriage return at the end of every line git reads."""
    done: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "-C", str(folder), *arguments], input=stdin.encode("utf-8", "surrogateescape"), capture_output=True, env=environment, check=False
    )
    out, err = (text.decode("utf-8", "surrogateescape") for text in (done.stdout, done.stderr))
    return subprocess.CompletedProcess(done.args, done.returncode, out, err)


class Repository:
    """The git repository in the current folder."""

    def __init__(self, folder: Path) -> None:
        self.folder: Final[Path] = folder

    def _run(self, arguments: Sequence[str], stdin: str = "") -> subprocess.CompletedProcess[str]:
        try:
            return _run_git(self.folder, arguments, stdin, None)
        except FileNotFoundError as error:
            raise GateError("git is not on PATH") from error

    def git(self, *arguments: str, stdin: str = "") -> str:
        """The output of a git command."""
        result: subprocess.CompletedProcess[str] = self._run(arguments, stdin)
        if result.returncode != 0:
            raise GateError(f"git {arguments[0]} failed: {result.stderr.strip()}")
        return result.stdout.strip()

    def ask(self, *arguments: str) -> bool:
        """The answer of a git command that says yes with 0 and no with 1."""
        result: subprocess.CompletedProcess[str] = self._run(arguments)
        if result.returncode not in (0, 1):
            raise GateError(f"git {arguments[0]} failed: {result.stderr.strip()}")
        return result.returncode == 0

    def find(self, *arguments: str) -> str | None:
        """The output of a git command, or None when git says there is no such thing."""
        result: subprocess.CompletedProcess[str] = self._run(arguments)
        return result.stdout.strip() if result.returncode == 0 else None

    def commit(self, revision: str) -> str | None:
        """The full name of the commit a revision stands for."""
        return self.find("rev-parse", "--verify", "--quiet", "--end-of-options", f"{revision}^{{commit}}")

    def path(self, name: str) -> Path:
        """Where git keeps something of its own, such as `hooks`."""
        return Path(self.git("rev-parse", "--path-format=absolute", "--git-path", name))

    def common_folder(self) -> Path:
        """The git folder all worktrees share."""
        return Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir"))

    def step_environment(self, environment: Mapping[str, str]) -> dict[str, str]:
        """The environment without the variables a git hook sets, which would point a step's git at this repository."""
        locating: set[str] = set(self.git("rev-parse", "--local-env-vars").split())
        return {name: value for name, value in environment.items() if name not in locating}


@contextlib.contextmanager
def clean_checkout(repository: Repository, commit: str, share: Sequence[str]) -> Iterator[Path]:
    """A new repository with this commit checked out, removed again at the end.

    It borrows the objects of the first one and has its remote branches and tags, so a step can read history. It is not a
    worktree: what a step commits or configures in it stays in it. Nor is it a `git archive`, which leaves out what a
    .gitattributes marks export-ignore.
    """
    top: Path = Path(repository.git("rev-parse", "--show-toplevel"))
    with tempfile.TemporaryDirectory(prefix="tree-gate-", ignore_cleanup_errors=True) as scratch:
        folder: Path = Path(scratch) / top.name
        folder.mkdir()
        environment: dict[str, str] = repository.step_environment(os.environ)

        def git(*arguments: str, stdin: str = "") -> None:
            result: subprocess.CompletedProcess[str] = _run_git(folder, arguments, stdin, environment)
            if result.returncode != 0:
                raise GateError(f"the clean checkout failed: git {arguments[0]}: {result.stderr.strip()}")

        git("init", "-q", "--template=", f"--object-format={repository.git('rev-parse', '--show-object-format')}")
        information: Path = folder / ".git/objects/info"
        information.mkdir(parents=True, exist_ok=True)
        (information / "alternates").write_bytes(os.fsencode(repository.path("objects")) + b"\n")
        shallow: Path = repository.path("shallow")
        if shallow.is_file():
            (folder / ".git/shallow").write_bytes(shallow.read_bytes())
        refs: str = repository.git("for-each-ref", "--format=create %(refname) %(objectname)", "refs/remotes", "refs/tags")
        if refs:
            git("update-ref", "--stdin", stdin=refs + "\n")
        git("-c", "core.hooksPath=/dev/null", "checkout", "-q", "--detach", commit)
        links: list[Path] = []
        try:
            for name in share:
                links.append(_link(top / name, folder / name))
            yield folder
        finally:
            for link in links:
                link.unlink(missing_ok=True)


def _link(source: Path, target: Path) -> Path:
    """Put a folder of the working copy, such as node_modules, into the checkout without copying it."""
    if target.is_symlink() or target.exists():
        raise GateError(f"{target.name} is in share and in the commit; the commit's own files must be the ones checked")
    if not source.is_dir():
        raise GateError(f"{source} is in share and is not there; install it first")
    target.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        # A junction needs no special right, and a symbolic link does.
        _winapi.CreateJunction(str(source.resolve()), str(target))
    else:
        target.symlink_to(source, target_is_directory=True)
    return target
