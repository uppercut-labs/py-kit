"""Whether the code a run used is what was committed, and if not, which files and what is in them."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

from uppercut_run_receipt.receipt import CleanSource, DirtySource, ReceiptError, Source, UnknownSource, hash_file, path_order


def read_source(root: Path, paths: tuple[str, ...] = ()) -> Source:
    """Compares the repository at root with its commit, or only the given paths in it.

    New files count as changes and ignored files do not. When Git cannot answer the source is unknown, never clean.
    A path that names nothing raises ReceiptError, because Git calls it clean.
    """
    for path in paths:
        if not (root / path).exists() and not _run_git(root, "ls-files", "--", path).stdout:
            raise ReceiptError(f"{path} is not in {root}, so looking at it would always say clean")
    commit: subprocess.CompletedProcess[bytes] = _run_git(root, "rev-parse", "--verify", "HEAD")
    status: subprocess.CompletedProcess[bytes] = _run_git(
        root,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--no-renames",
        "--ignore-submodules=none",
        "--",
        *paths,
    )
    if status.returncode != 0:
        return UnknownSource(f"git status failed: {_first_line(status.stderr)}", paths)
    if commit.returncode != 0:
        return UnknownSource("the repository has no commit yet", paths)
    head: str = commit.stdout.decode("ascii").strip()
    entries: list[bytes] = [entry for entry in status.stdout.split(b"\0") if entry]
    if not entries:
        return CleanSource(head, paths)
    top: Path = Path(os.fsdecode(_run_git(root, "rev-parse", "--show-toplevel").stdout).rstrip("\n"))
    try:
        # Each entry is two status letters, a space and the path. A folder ends in a slash.
        changes: list[str] = sorted({entry[3:].decode("utf-8").rstrip("/") for entry in entries}, key=path_order)
        contents: list[str] = [_describe(top / change) for change in changes]
    except UnicodeDecodeError:
        return UnknownSource("the name of a changed file is not UTF-8", paths)
    except ReceiptError as error:
        return UnknownSource(f"a changed file could not be read: {error}", paths)
    return DirtySource(head, tuple(changes), changes_digest(list(zip(changes, contents, strict=True))), paths)


def changes_digest(changes: list[tuple[str, str]]) -> str:
    """One hash for a set of changes: the README's rule, over (path, description) pairs already in path order."""
    lines: list[bytes] = [
        path.encode("utf-8") + b"\0" + description.encode("ascii") + b"\n" for path, description in changes
    ]
    return hashlib.sha256(b"".join(lines)).hexdigest()


def _describe(path: Path) -> str:
    if path.is_symlink():
        return f"link:{hashlib.sha256(os.fsencode(path.readlink().as_posix())).hexdigest()}"
    if not path.exists():
        return "gone"
    if not path.is_dir():
        return f"file:{hash_file(path)[0]}"
    # Git reports a repository inside this one as a folder: a submodule, or a clone that was never added.
    inner: Source = read_source(path)
    match inner:
        case CleanSource(commit=commit):
            return f"repository:{commit}:clean"
        case DirtySource(commit=commit, digest=digest):
            return f"repository:{commit}:{digest}"
        case UnknownSource(reason=reason):
            raise ReceiptError(f"{path.name}: {reason}")
    raise AssertionError(f"unexpected {inner!r}")


def _run_git(folder: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    # In a Git hook, GIT_DIR and GIT_INDEX_FILE would answer for another folder. The lock is left alone so that a
    # receipt never makes a commit somewhere else fail.
    env: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    # A path means itself, whatever characters it has.
    env["GIT_LITERAL_PATHSPECS"] = "1"
    env["LC_ALL"] = "C"
    try:
        return subprocess.run(["git", *arguments], cwd=folder, env=env, capture_output=True, check=False)
    except OSError as error:
        return subprocess.CompletedProcess(["git", *arguments], 127, b"", str(error.strerror).encode())


def _first_line(text: bytes) -> str:
    lines: list[str] = text.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0] if lines else "it gave no reason"
