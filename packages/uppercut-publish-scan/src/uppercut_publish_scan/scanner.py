"""Search trees, commits, messages and archives with one set of rules, and count what was examined."""

from __future__ import annotations

import bisect
import dataclasses
import os
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, TypeAlias

from .content import Content, Piece, Text, Unread, contents, is_archive, texts
from .gitrepo import FileVersion, GitObject, Repository, TreeFile
from .rules import SAMPLE_FILE, SECRET_FILES, Allowance, RuleSet, path_matches, unescaped

SHORT_COMMIT: Final[int] = 10
ALL_REFS: Final[tuple[str, ...]] = ("--exclude=refs/stash", "--all")

Place: TypeAlias = Literal["text", "name", "header"]
PLACES: Final[dict[Place, str]] = {"text": "", "name": " (in the name)", "header": " (in the author, committer or tag lines)"}

PERSON: Final[re.Pattern[str]] = re.compile(r"^(author|committer|tagger) (.*?) ?<([^>\n]*)>.*$", re.MULTILINE)
SIGNATURE: Final[re.Pattern[str]] = re.compile(r"-----BEGIN (PGP|SSH) SIGNATURE-----.*?-----END \1 SIGNATURE-----", re.DOTALL)


class NothingExaminedError(Exception):
    """A target held nothing to look at, which is not the same as being clean."""


class CutOffError(Exception):
    """The history asked for is not all here."""


@dataclass(frozen=True)
class Finding:
    """Something that must not leave, or that is missing. It never holds the text that matched."""

    rule: str
    detail: str
    file: str
    line: int | None = None
    commit: str | None = None

    def __str__(self) -> str:
        place: str = self.file + (f":{self.line}" if self.line is not None else "")
        when: str = f" (commit {self.commit[:SHORT_COMMIT]})" if self.commit else ""
        return f"{place}{when}: {self.rule}: {self.detail}"


@dataclass
class Report:
    """The result of a run."""

    findings: list[Finding] = field(default_factory=list)
    files: int = 0
    packed_files: int = 0
    commits: int = 0
    messages: int = 0
    skipped: int = 0
    allowed: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether nothing was found."""
        return not self.findings


def _shown(path: str) -> str:
    """A file name git or the disk gave, with bytes that are not UTF-8 made printable."""
    return os.fsencode(path).decode("utf-8", "replace").replace(os.sep, "/")


class _Lines:
    """Turns a position in a text into a line number."""

    def __init__(self, text: str, numbers: Sequence[int] | None) -> None:
        self._ends: Final[list[int]] = [match.start() for match in re.finditer("\n", text)]
        self._numbers: Final[Sequence[int] | None] = numbers

    def at(self, position: int) -> int:
        index: int = bisect.bisect_left(self._ends, position)
        return index + 1 if self._numbers is None else self._numbers[index]


class Scanner:
    """Runs one set of rules over one or more targets and collects a single report."""

    def __init__(
        self,
        rules: RuleSet,
        *,
        allow: Iterable[Allowance] = (),
        skip: Iterable[str] = (),
        require: Iterable[str] = (),
        words_file: Path | None = None,
        allow_empty: bool = False,
    ) -> None:
        self._rules: Final[RuleSet] = rules
        self._allow: Final[tuple[Allowance, ...]] = tuple(allow)
        self._skip: Final[tuple[str, ...]] = tuple(skip)
        self._require: Final[tuple[str, ...]] = tuple(require)
        self._words_file: Final[Path | None] = words_file.resolve() if words_file else None
        self._allow_empty: Final[bool] = allow_empty
        self._report: Final[Report] = Report()
        self._reported: Final[set[tuple[object, ...]]] = set()
        self._used: Final[set[Allowance]] = set()
        self._present: Final[set[str]] = set()

    # Targets

    def tree(self, folder: Path) -> list[Path]:
        """Every file git would publish from a folder: tracked, or new and not ignored. Outside git, every file.

        Returns the files read from disk, relative to the folder.
        """
        repository: Repository = Repository(folder)
        if not repository.is_repository():
            return self.folder(folder)
        before: int = self._report.files
        on_disk: list[Path] = []
        index_only: list[TreeFile] = []
        for file in repository.tree_files():
            path: Path = folder / file.path
            if path.is_symlink() or path.is_file():
                on_disk.append(Path(file.path))
                self._disk_file(folder, Path(file.path))
            elif file.blob and not path.is_dir():
                index_only.append(file)
        # Deleted on disk but not in git: the next commit still holds it.
        for file, blob in zip(index_only, repository.objects(file.blob for file in index_only), strict=True):
            self._examine(_shown(file.path), blob.data)
        self._must_have(before, self._report.files, f"{folder} has no file that git would publish")
        return on_disk

    def folder(self, folder: Path) -> list[Path]:
        """Every file in a folder, whether or not git ignores it. Returns them, relative to the folder."""
        if not folder.is_dir():
            raise NothingExaminedError(f"{folder} is not a folder")
        before: int = self._report.files
        found: list[Path] = sorted(_files_below(folder))
        for path in found:
            self._disk_file(folder, path)
        self._must_have(before, self._report.files, f"{folder} has no files")
        return found

    def staged(self, repository: Repository) -> None:
        """Every file the next commit would add or change, as it is staged."""
        versions: list[FileVersion] = repository.staged()
        before: int = self._report.files
        for version, blob in zip(versions, repository.objects(version.blob for version in versions), strict=True):
            self._examine(version.path, blob.data)
        self._must_have(before, self._report.files, "nothing is staged")

    def history(self, repository: Repository) -> None:
        """Every commit, message, branch and tag of a repository, stash left out."""
        refs: list[tuple[str, str]] = repository.refs()
        for name, _ in refs:
            self._check_text(Piece(name, name, b""), Text("lines", name), place="name")
        tags: list[tuple[str, str]] = [ref for ref in refs if ref[1]]
        for (name, _), tag in zip(tags, repository.objects(target for _, target in tags), strict=True):
            self._message_object(tag, f"tag {name.removeprefix('refs/tags/')}")
        self.commits(repository, ALL_REFS)

    def commits(self, repository: Repository, revisions: Sequence[str]) -> None:
        """Every file version and message that the commits `git rev-list` names for these revisions brought in."""
        commits: list[str] = repository.commits(revisions)
        if repository.cut_off(commits):
            raise CutOffError("this is a shallow clone and the commits before it are missing; run git fetch --unshallow first")
        for commit in repository.objects(commits):
            self._message_object(commit, f"commit {commit.name[:SHORT_COMMIT]}")
        first_seen: dict[tuple[str, str], FileVersion] = {}
        for version in repository.changes(commits):
            first_seen.setdefault((version.blob, version.path), version)
        clean_lines: set[str] = set()
        versions: list[FileVersion] = sorted(first_seen.values(), key=lambda version: version.path)
        for version, blob in zip(versions, repository.objects(version.blob for version in versions), strict=True):
            self._examine(version.path, blob.data, version.commit, clean_lines)
        self._report.commits += len(commits)
        self._must_have(0, len(commits), "there are no commits to look at")

    def message(self, repository: Repository, path: Path) -> None:
        """One commit message in a file, as git hands it to a commit-msg hook."""
        text: bytes = repository.message(path.read_bytes())
        self._must_have(0, len(text.strip()), "the commit message is empty")
        self._report.messages += 1
        for reading in texts(text):
            self._check_text(Piece("commit message", "", b""), reading, message=True)

    def archive(self, path: Path) -> None:
        """A packed file: npm tarball, wheel, source tarball, .nupkg, .zip or a compressed file."""
        data: bytes = path.read_bytes()
        if not is_archive(data):
            raise NothingExaminedError(f"{path} is not an archive this scan can open")
        before: int = self._report.packed_files
        self._examine(_shown(path.name), data)
        self._must_have(before, self._report.packed_files, f"{path} has no files in it")

    def file(self, path: Path) -> None:
        """One file that is released as it is, such as a script. A packed one is opened."""
        data: bytes = path.read_bytes()
        self._must_have(0, len(data), f"{path} is empty")
        self._examine(_shown(path.name), data)

    def add(self, findings: Iterable[Finding]) -> None:
        """Add findings from another tool."""
        for finding in findings:
            self._add(dataclasses.replace(finding, file=self._rules.masked(finding.file)), finding.file, finding.file)

    def report(self) -> Report:
        """The findings so far, with what `require` names and nothing matched."""
        for glob in self._require:
            if not any(path_matches(glob, path) for path in self._present):
                self._add(Finding("missing", f"no file matches {glob}", "."), "", "")
        self._report.notes[:] = [f"allow file line {entry.line} matched nothing: {entry.rule} {entry.glob}" for entry in self._allow if entry not in self._used]
        return self._report

    # Searching

    def _must_have(self, before: int, after: int, otherwise: str) -> None:
        if after == before and not self._allow_empty:
            raise NothingExaminedError(otherwise)

    def _disk_file(self, folder: Path, relative: Path) -> None:
        path: Path = folder / relative
        label: str = _shown(str(relative))
        if path.is_symlink():
            self._examine(label, os.fsencode(os.readlink(path)))
        elif not path.is_file():
            self._add(Finding("unread", "it is not an ordinary file", self._rules.masked(label)), label, label)
        elif self._words_file is not None and path.name == self._words_file.name and path.resolve() == self._words_file:
            self._add(Finding("word-list", "the private word list itself", self._rules.masked(label)), label, label)
            self._report.files += 1
        else:
            self._examine(label, path.read_bytes())

    def _is_skipped(self, *paths: str) -> bool:
        return any(path_matches(glob, path) for glob in self._skip for path in paths)

    def _examine(self, path: str, data: bytes, commit: str | None = None, clean_lines: set[str] | None = None) -> None:
        if self._is_skipped(path):
            self._report.skipped += 1
            return
        self._report.files += 1
        self._check_path(Piece(path, path, b""), commit)
        packed: bool = is_archive(data)
        content: Content
        for content in contents(path, path, data):
            if packed and self._is_skipped(content.path, content.label):
                self._report.skipped += 1
                continue
            if isinstance(content, Unread):
                self._add(Finding("unread", content.reason, self._rules.masked(content.label), None, commit), content.path, content.label)
                continue
            if packed and content.kind != "note":
                self._report.packed_files += content.kind == "file"
                self._check_path(content, commit)
            for text in texts(content.data, beyond_ascii=self._rules.beyond_ascii):
                self._check_text(content, text, commit=commit, clean_lines=clean_lines)

    def _check_path(self, piece: Piece, commit: str | None) -> None:
        self._present.add(piece.path)
        self._check_text(piece, Text("lines", piece.path), commit=commit, place="name")
        if self._rules.secret_files and SECRET_FILES.search(piece.path) and not SAMPLE_FILE.search(piece.path):
            self._add(Finding("secret-file", "a file that usually holds a secret", self._rules.masked(piece.label), None, commit), piece.path, piece.label)
        for glob in self._rules.forbidden_files:
            if path_matches(glob, piece.path):
                self._add(Finding("forbidden-file", f"matches {glob}", self._rules.masked(piece.label), None, commit), piece.path, piece.label)

    def _check_text(
        self, piece: Piece, text: Text, *, commit: str | None = None, clean_lines: set[str] | None = None, message: bool = False, place: Place = "text"
    ) -> None:
        body: str = text.text
        all_lines: list[str] = []
        numbers: list[int] | None = None
        if clean_lines is not None and text.kind == "lines":
            # The versions of a file share most of their lines, so a line that was clean once is not searched again.
            all_lines = body.split("\n")
            numbers = [number for number, line in enumerate(all_lines, 1) if line not in clean_lines]
            body = "\n".join(all_lines[number - 1] for number in numbers)
        noisy: bool | None = None if text.kind == "lines" else text.kind == "readable"
        dirty: set[int] = set()
        for reading in (body, unescaped(body)):
            lines: _Lines | None = None  # both readings have the same lines, at different positions
            for hit in self._rules.find(reading, message=message, noisy=noisy) if reading else ():
                line: int | None = None
                same: object = None
                if text.kind == "lines" and place == "text":
                    lines = lines or _Lines(reading or body, numbers)
                    line = lines.at(hit.start)
                    dirty.add(line)
                    same = all_lines[line - 1] if all_lines else line
                detail: str = hit.rule.detail + PLACES[place]
                self._add(Finding(hit.rule.name, detail, self._rules.masked(piece.label), line, commit), piece.path, piece.label, same)
        if clean_lines is not None and numbers is not None:
            clean_lines.update(all_lines[number - 1] for number in numbers if number not in dirty)

    def _message_object(self, target: GitObject, label: str) -> None:
        """A commit or tag object: who made it, and what they wrote."""
        for reading in texts(target.data):
            head, _, body = reading.text.partition("\n\n")
            if self._rules.commit_emails:
                for match in PERSON.finditer(head):
                    if match.group(3).lower() not in self._rules.commit_emails:
                        detail: str = f"the {match.group(1)} email is not one of the allowed addresses"
                        self._add(Finding("commit-email", detail, self._rules.masked(label)), "", label)
                head = PERSON.sub(r"\1 \2", head)
            piece: Piece = Piece(label, "", b"")
            self._check_text(piece, Text("lines", SIGNATURE.sub("", head)), place="header")
            self._check_text(piece, Text("lines", SIGNATURE.sub("", body)), message=True)

    def _add(self, finding: Finding, path: str, label: str, same: object = None) -> None:
        """Record a finding once. `same` is what makes two of them the same: the line's text in history, else its number."""
        key: tuple[object, ...] = (finding.rule, finding.detail, finding.file, same if same is not None else finding.line)
        if key in self._reported:
            return
        self._reported.add(key)
        for entry in self._allow:
            if entry.rule in ("*", finding.rule) and (path_matches(entry.glob, path) or path_matches(entry.glob, label)):
                self._used.add(entry)
                self._report.allowed += 1
                return
        self._report.findings.append(finding)


def _files_below(folder: Path) -> Iterator[Path]:
    """Every file and link under a folder, relative to it, without its own top-level .git."""
    for current, folders, names in os.walk(folder, onerror=_raise):
        here: Path = Path(current)
        if here == folder and ".git" in folders:
            folders.remove(".git")
        links: list[str] = [name for name in folders if (here / name).is_symlink()]
        for name in (*names, *links):
            yield (here / name).relative_to(folder)


def _raise(error: OSError) -> None:
    raise error
