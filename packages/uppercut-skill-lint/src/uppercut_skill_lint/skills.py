"""Find skills in folders and read them."""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

ENTRY_NAME: Final[str] = "SKILL.md"
SKIPPED_FOLDERS: Final[frozenset[str]] = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})


@dataclass(frozen=True)
class SkillFolder:
    """A folder with a SKILL.md, and where it was found."""

    path: Path
    root: Path
    """The path the search started from."""

    @property
    def entry(self) -> Path:
        return self.path / ENTRY_NAME


def _fail(error: OSError) -> None:
    raise error


def walk_files(root: Path) -> Iterator[Path]:
    """Every file under a folder, in path order, without caches and without following links to folders.

    A folder that cannot be read raises, because what is in it would pass unseen.
    """
    for folder, names, files in os.walk(root, onerror=_fail):
        names[:] = sorted(name for name in names if name not in SKIPPED_FOLDERS)
        yield from (Path(folder, name) for name in sorted(files))


def is_skipped(path: Path, root: Path, patterns: Sequence[str]) -> bool:
    """Whether a path under a root matches one of the patterns. `*` matches `/` too."""
    relative: str = path.relative_to(root).as_posix()
    return any(fnmatch.fnmatchcase(relative, pattern) for pattern in patterns)


def is_allowed(rule: str, file: Path, roots: Sequence[Path], allowances: Sequence[str]) -> bool:
    """Whether one of the `rule:path` allowances covers a finding. The path is a pattern from the folder being checked."""
    return any(
        name == rule and is_skipped(file, root, (pattern,))
        for name, _, pattern in (allowance.partition(":") for allowance in allowances)
        for root in roots
        if file.is_relative_to(root)
    )


def find_skills(root: Path, skip: Sequence[str] = ()) -> tuple[SkillFolder, ...]:
    """The skills under a path. The path may also be one skill's own folder."""
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a folder")
    whole: Path = root.resolve()
    return tuple(
        SkillFolder(path=file.parent, root=whole)
        for file in walk_files(whole)
        if file.name == ENTRY_NAME and not is_skipped(file, whole, skip)
    )
