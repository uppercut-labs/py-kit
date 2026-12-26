"""Read a git repository through plumbing commands, whose output no setting of the user changes."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

SUBMODULE: Final[str] = "160000"


class GitError(Exception):
    """Git could not answer."""


@dataclass(frozen=True)
class GitObject:
    """One object of the repository."""

    name: str
    kind: str
    data: bytes


@dataclass(frozen=True)
class FileVersion:
    """A file as a commit or the index holds it. `commit` is empty for the index."""

    commit: str
    path: str
    blob: str


@dataclass(frozen=True)
class TreeFile:
    """A file git would publish. `blob` is empty for one git does not track yet."""

    path: str
    blob: str


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


LOCATING_VARIABLES: Final[frozenset[str]] = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_WORK_TREE",
})  # fmt: skip
"""A git hook sets these. They name the repository the hook runs for, whatever folder a command is pointed at."""


def _environment(folder: Path) -> dict[str, str]:
    here: bool = folder.resolve() == Path.cwd()
    kept: dict[str, str] = {name: value for name, value in os.environ.items() if here or name not in LOCATING_VARIABLES}
    # A replace ref shows git another object than the one a push sends.
    return {**kept, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0"}


class Repository:
    """The git repository that holds `folder`."""

    def __init__(self, folder: Path) -> None:
        self.folder: Final[Path] = folder

    def git(self, *arguments: str, stdin: bytes = b"") -> bytes:
        """The output of a git command."""
        try:
            result: subprocess.CompletedProcess[bytes] = subprocess.run(
                ["git", "-C", str(self.folder), *arguments], input=stdin, capture_output=True, env=_environment(self.folder), check=False
            )
        except FileNotFoundError as error:
            raise GitError("git is not on PATH") from error
        if result.returncode != 0:
            message: str = _text(result.stderr).strip()
            raise GitError(f"git {arguments[0]} failed: {message.splitlines()[0] if message else f'status {result.returncode}'}")
        return result.stdout

    def is_repository(self) -> bool:
        """Whether the folder is inside a git work tree."""
        try:
            return self.git("rev-parse", "--is-inside-work-tree").strip() == b"true"
        except GitError:
            return False

    def tree_files(self) -> list[TreeFile]:
        """Every file under the folder that git tracks, or would track because nothing ignores it."""
        files: dict[str, TreeFile] = {}
        for record in filter(None, self.git("ls-files", "-s", "-z").split(b"\0")):
            meta, _, path = record.partition(b"\t")
            mode, blob, _stage = _text(meta).split()
            if mode != SUBMODULE:
                files[os.fsdecode(path)] = TreeFile(os.fsdecode(path), blob)
        for path in filter(None, self.git("ls-files", "-z", "--others", "--exclude-standard").split(b"\0")):
            files[os.fsdecode(path)] = TreeFile(os.fsdecode(path), "")
        return [files[name] for name in sorted(files)]

    def staged(self) -> list[FileVersion]:
        """Every file the next commit adds or changes."""
        return list(_versions(self.git("diff-index", "--cached", "--raw", "-z", "-r", "--no-renames", self._head())))

    def _head(self) -> str:
        try:
            return _text(self.git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")).strip()
        except GitError:
            return _text(self.git("hash-object", "-t", "tree", "--stdin")).strip()

    def commits(self, revisions: Sequence[str]) -> list[str]:
        """The commits that `git rev-list` names for these revisions, oldest first."""
        return _text(self.git("rev-list", "--reverse", "--topo-order", *revisions, "--")).split()

    def cut_off(self, commits: Iterable[str]) -> bool:
        """Whether a shallow clone hides the parents of one of these commits."""
        listing: Path = self.folder / _text(self.git("rev-parse", "--git-path", "shallow")).strip()
        return listing.is_file() and not set(listing.read_text(encoding="ascii").split()).isdisjoint(commits)

    def changes(self, commits: Sequence[str]) -> list[FileVersion]:
        """Every file version these commits introduce. For a merge, that is what differs from all of its parents."""
        stdin: bytes = "".join(f"{commit}\n" for commit in commits).encode("ascii")
        return list(_versions(self.git("diff-tree", "--stdin", "--raw", "-z", "-r", "-c", "--root", "--no-renames", stdin=stdin)))

    def refs(self) -> list[tuple[str, str]]:
        """The name of every branch and tag, with the annotated tag object it points at, if any."""
        lines: list[str] = _text(self.git("for-each-ref", "--format=%(refname) %(objecttype) %(objectname)", "refs/heads", "refs/tags")).splitlines()
        parts: list[list[str]] = [line.rsplit(" ", 2) for line in lines]
        return [(name, target if kind == "tag" else "") for name, kind, target in parts]

    def objects(self, names: Iterable[str]) -> Iterator[GitObject]:
        """Read many objects with one git process."""
        with tempfile.TemporaryFile() as wanted:
            wanted.write("".join(f"{name}\n" for name in names).encode("utf-8", "surrogateescape"))
            wanted.seek(0)
            with subprocess.Popen(
                ["git", "-C", str(self.folder), "cat-file", "--batch"],
                stdin=wanted,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=_environment(self.folder),
            ) as process:
                if process.stdout is None:
                    raise GitError("git cat-file has no output")
                yield from _batch(process.stdout)
            if process.returncode != 0:
                raise GitError(f"git cat-file stopped with status {process.returncode}")

    def message(self, text: bytes) -> bytes:
        """A commit message the way git keeps it: without comment lines, and without the diff `commit -v` puts below."""
        kept: list[bytes] = []
        for line in text.splitlines(keepends=True):
            if b"------------------------ >8 ------------------------" in line:
                break
            kept.append(line)
        return self.git("stripspace", "--strip-comments", stdin=b"".join(kept))


def _batch(stream: IO[bytes]) -> Iterator[GitObject]:
    while header := stream.readline():
        parts: list[str] = _text(header).split()
        if len(parts) != 3:
            raise GitError(f"object {parts[0] if parts else '?'} is missing from the repository")
        data: bytes = stream.read(int(parts[2]))
        if len(data) != int(parts[2]):
            raise GitError(f"object {parts[0]} was cut short")
        stream.read(1)
        yield GitObject(parts[0], parts[1], data)


def _versions(raw: bytes) -> Iterator[FileVersion]:
    """Parse `--raw -z` records. A merge's record starts with one colon for each parent."""
    commit: str = ""
    fields: Iterator[bytes] = iter(raw.split(b"\0"))
    for field in fields:
        if not field:
            continue
        if not field.startswith(b":"):
            commit = _text(field).strip()
            continue
        parents: int = len(field) - len(field.lstrip(b":"))
        meta: list[str] = _text(field[parents:]).split()
        path: str = _text(next(fields))
        mode: str = meta[parents]
        blob: str = meta[2 * parents + 1]
        if mode != SUBMODULE and blob.strip("0"):
            yield FileVersion(commit, path, blob)
