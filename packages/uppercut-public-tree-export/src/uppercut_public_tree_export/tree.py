"""Sort the files of a commit into public and internal, and read the public ones."""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from uppercut_publish_scan import Repository

from .config import CONFIG_NAME, Config, Entry, Replacement

LINK: Final[str] = "120000"
SUBMODULE: Final[str] = "160000"
LFS_POINTER: Final[bytes] = b"version https://git-lfs.github.com/spec/"
EXECUTABLE: Final[str] = "100755"


class NotPublishableError(Exception):
    """The public copy may not go out as it is. Each line of `problems` is one thing to fix."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems: Final[tuple[str, ...]] = tuple(problems)


@dataclass(frozen=True)
class SourceFile:
    """A file as the source commit holds it."""

    path: str
    mode: str
    blob: str


@dataclass(frozen=True)
class PublicFile:
    """A file of the public copy."""

    data: bytes
    executable: bool


@dataclass(frozen=True)
class PublicTree:
    """The files of the public copy, and how they came to be."""

    files: Mapping[str, PublicFile]
    left_out: Mapping[str, tuple[str, ...]]
    """The internal files, by the entry that keeps them in."""
    overlaid: tuple[str, ...]
    replaced: Mapping[str, int]
    notes: tuple[str, ...]


def source_files(repository: Repository, commit: str) -> list[SourceFile]:
    """Every file of a commit."""
    files: list[SourceFile] = []
    for record in filter(None, repository.git("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0")):
        meta, _, path = record.partition(b"\t")
        mode, _, blob = meta.decode("ascii").split()
        files.append(SourceFile(os.fsdecode(path), mode, blob))
    return files


def deciding_entry(entries: Iterable[Entry], path: str) -> Entry | None:
    """The entry that decides one file: the one with the longest fixed start.

    A pattern beats the folder it starts in, and internal wins what is still a tie.
    """
    best: Entry | None = None
    best_rank: tuple[int, bool, bool] = (-1, False, False)
    for entry in entries:
        fixed: int
        if entry.is_glob:
            fixed = min(entry.path.index(char) for char in "*?[" if char in entry.path)
            matches: bool = fnmatch.fnmatchcase(path, entry.path)
        else:
            fixed = len(entry.path) + (not entry.path.endswith("/"))
            matches = path.startswith(entry.path) if entry.path.endswith("/") else path == entry.path
        rank: tuple[int, bool, bool] = (fixed, entry.is_glob, not entry.public)
        if matches and rank > best_rank:
            best, best_rank = entry, rank
    return best


def _replaced(data: bytes, replacement: Replacement) -> tuple[bytes, int]:
    """The data with a replacement made, and how often. Only UTF-8 text is changed."""
    if b"\0" in data:
        return data, 0
    try:
        text: str = data.decode("utf-8")
    except UnicodeDecodeError:
        return data, 0
    changed, count = replacement.find.subn(replacement.text, text)
    return (changed.encode("utf-8"), count) if count else (data, 0)


def _missing_slashes(entries: Iterable[Entry], paths: Iterable[str]) -> list[str]:
    """Entries that name a folder without the `/` that makes them cover what is in it."""
    folders: set[str] = {path[:index] for path in paths for index, char in enumerate(path) if char == "/"}
    return [f"{entry.path} is a folder; write {entry.path}/ to cover the files in it" for entry in entries if entry.path in folders]


def _outranked(entries: Iterable[Entry], public: Iterable[str]) -> list[str]:
    """A note for each internal pattern such as `*.env` that loses to a longer public entry, which its author may not expect."""
    paths: tuple[str, ...] = tuple(public)
    notes: list[str] = []
    for entry in entries:
        # An internal * alone means "everything else", so it is there to lose.
        if entry.public or not entry.is_glob or not entry.path.strip("*"):
            continue
        lost: list[str] = [path for path in paths if fnmatch.fnmatchcase(path, entry.path)]
        if lost:
            notes.append(f"internal entry {entry.path} matches {len(lost)} public files, such as {lost[0]}; a longer public entry decided")
    return notes


def build_tree(repository: Repository, commit: str, config: Config, own_file: str | None) -> PublicTree:
    """The public copy of a commit. `own_file` is where the settings file lies in it; it and a public-tree.toml stay internal by themselves."""
    prefix: str | None = f"{config.overlay}/" if config.overlay else None
    chosen: dict[str, SourceFile] = {}
    overlay: dict[str, SourceFile] = {}
    left_out: dict[str, list[str]] = {}
    used: set[Entry] = set()
    sources: list[SourceFile] = source_files(repository, commit)
    problems: list[str] = _missing_slashes(config.entries, (file.path for file in sources))
    for file in sources:
        if prefix and file.path.startswith(prefix):
            overlay[file.path.removeprefix(prefix)] = file
            continue
        # Also with settings from elsewhere: the committed ones list the internal files by name.
        if file.path in (own_file, CONFIG_NAME):
            left_out.setdefault(file.path, []).append(file.path)
            continue
        entry: Entry | None = deciding_entry(config.entries, file.path)
        if entry is None:
            problems.append(f"{file.path} is in neither list; add it to public or internal")
            continue
        used.add(entry)
        if entry.public:
            chosen[file.path] = file
        else:
            left_out.setdefault(entry.path, []).append(file.path)
    if prefix and not overlay:
        problems.append(f"the overlay folder {config.overlay} has no files in this commit")
    wanted: dict[str, SourceFile] = {**chosen, **overlay}
    names: list[str] = sorted(wanted)
    for file in (wanted[path] for path in names):
        if file.mode in (LINK, SUBMODULE):
            problems.append(f"{file.path} is a {'link' if file.mode == LINK else 'submodule'}; only files can be exported")
    if not wanted:
        problems.append("no file is public")
    if problems:
        raise NotPublishableError(problems)

    files: dict[str, PublicFile] = {}
    replaced: dict[str, int] = {}
    hits: list[int] = [0] * len(config.replacements)
    for path, source in zip(names, repository.objects(wanted[path].blob for path in names), strict=True):
        data: bytes = source.data
        if data.startswith(LFS_POINTER):
            problems.append(f"{path} is a Git LFS pointer, so the commit does not hold its content")
        for index, replacement in enumerate(config.replacements):
            if fnmatch.fnmatchcase(path, replacement.files):
                count: int
                data, count = _replaced(data, replacement)
                hits[index] += count
                if count:
                    replaced[path] = replaced.get(path, 0) + count
        files[path] = PublicFile(data, wanted[path].mode == EXECUTABLE)
    if problems:
        raise NotPublishableError(problems)
    notes: list[str] = [f"{'public' if entry.public else 'internal'} entry {entry.path} matches no file" for entry in config.entries if entry not in used]
    notes += _outranked(config.entries, sorted(chosen))
    notes += [f"[[replace]] number {number} changed nothing" for number, count in enumerate(hits, 1) if not count]
    return PublicTree(files, {name: tuple(paths) for name, paths in left_out.items()}, tuple(sorted(overlay)), replaced, tuple(notes))
