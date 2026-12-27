"""Build the public copy beside its destination, scan it, and only then move it into place."""

from __future__ import annotations

import dataclasses
import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from uppercut_publish_scan import Options, Report, Repository, run

from .config import CommitSettings, Config, ScanSettings
from .tree import NotPublishableError, PublicFile, PublicTree, build_tree

CHECK_TIMEOUT_SECONDS: Final[int] = 3600
WORDS_VARIABLE: Final[str] = "PUBLISH_SCAN_WORDS"


class ExportError(Exception):
    """The export could not run."""


@dataclass(frozen=True)
class Request:
    """What to export, and where to."""

    repo: Path
    revision: str
    config: Config
    config_path: str | None
    """Where the settings file lies in the repository, or None when it is not in it."""
    out: Path | None
    """None to go through everything and keep nothing."""
    onto: Path | None = None
    """A clone of the public repository, to add one commit to its history instead of starting a new one."""
    words: Path | None = None
    message: str | None = None


@dataclass(frozen=True)
class Result:
    """What an export made."""

    source_commit: str
    tree: PublicTree
    scan: Report
    public_commit: str | None


def _clean_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Git without anyone's settings, so a hook, a template or a signing key of this machine leaves no trace in the commit."""
    kept: dict[str, str] = {name: value for name, value in environment.items() if not name.startswith("GIT_")}
    return {**kept, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(folder: Path, *arguments: str, stdin: bytes = b"") -> str:
    result: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "-C", str(folder), *arguments], input=stdin, capture_output=True, env=_clean_environment(os.environ), check=False
    )
    if result.returncode != 0:
        raise ExportError(f"git {arguments[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout.decode("utf-8", "replace").strip()


def _quoted(path: str) -> bytes:
    """A path the way git fast-import reads it, whatever characters it holds."""
    raw: bytes = os.fsencode(path)
    escapes: dict[int, bytes] = {ord('"'): b'\\"', ord("\\"): b"\\\\", ord("\n"): b"\\n"}
    return b'"' + b"".join(escapes.get(byte, bytes([byte])) for byte in raw) + b'"'


def _import_stream(files: Mapping[str, PublicFile], settings: CommitSettings, message: str, when: int, parent: str | None) -> bytes:
    """One commit that holds exactly these files, byte for byte.

    `git add` would leave out what a .gitignore names and rewrite line endings as a .gitattributes asks.
    """
    person: str = f"{settings.name} <{settings.email}> {when} +0000"
    text: bytes = message.strip().encode("utf-8") + b"\n"
    parts: list[bytes] = [f"commit refs/heads/main\nauthor {person}\ncommitter {person}\ndata {len(text)}\n".encode(), text]
    if parent is not None:
        parts.append(f"from {parent}\ndeleteall\n".encode("ascii"))
    for path, file in sorted(files.items()):
        parts += [
            b"M 100755 " if file.executable else b"M 100644 ",
            b"inline ",
            _quoted(path),
            b"\n",
            f"data {len(file.data)}\n".encode("ascii"),
            file.data,
            b"\n",
        ]
    return b"".join(parts)


def _write(folder: Path, files: Mapping[str, PublicFile]) -> None:
    for path, file in files.items():
        target: Path = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(file.data)
        if file.executable:
            target.chmod(target.stat().st_mode | 0o111)


@dataclass(frozen=True)
class PublicHistory:
    """The history that a new commit goes on top of."""

    last_commit: str
    is_public: bool
    """Every commit is on the clone's remote already, so only the new one needs a scan."""


def _public_branch(base: Path) -> str | None:
    """The remote's `main` as the clone last saw it, or None when the clone has no remote at all."""
    upstream: str = _git(base, "for-each-ref", "--format=%(upstream)", "refs/heads/main")
    if upstream.startswith("refs/remotes/"):
        return upstream
    remotes: list[str] = _git(base, "remote").splitlines()
    if len(remotes) > 1:
        raise ExportError(f"{base} has several remotes; run git branch --set-upstream-to=REMOTE/main main there, to say which one is public")
    return f"refs/remotes/{remotes[0]}/main" if remotes else None


def _refuse_unpushed(base: Path, public: str) -> None:
    """Stop when `main` holds commits that its remote does not: they would go out with the new one, and nothing has looked at them."""
    if not _git(base, "for-each-ref", public):
        raise ExportError(f"{base} does not know what is on its remote; run git fetch there")
    unpushed: list[str] = _git(base, "log", "--format=%h %s", "refs/heads/main", f"^{public}").splitlines()
    if unpushed:
        raise NotPublishableError([
            f"{base} holds commits that its remote does not have, and they would go out too; push or remove them, or run git fetch there",
            *(f"  {line}" for line in unpushed),
        ])


def _start_from(base: Path, stage: Path) -> PublicHistory:
    """Copy the history of the public repository's `main` into the stage, without its files."""
    branch: str = _git(base, "symbolic-ref", "--short", "HEAD")
    if branch != "main":
        raise ExportError(f"{base} is on {branch}; check out main there first")
    public: str | None = _public_branch(base)
    if public is not None:
        _refuse_unpushed(base, public)
    shutil.rmtree(stage)
    # Other branches, tags and loose objects of the clone may never have been public either.
    _git(base, "clone", "-q", "--no-checkout", "--no-local", "--no-tags", "--single-branch", "--branch", "main", ".", str(stage))
    _git(stage, "remote", "remove", "origin")
    return PublicHistory(_git(stage, "rev-parse", "--verify", "HEAD^{commit}"), is_public=public is not None)


def _commit(stage: Path, tree: PublicTree, settings: CommitSettings, message: str, when: int, parent: str | None) -> str:
    if parent is None:
        _git(stage, "init", "-q", "-b", "main", "--template=")
    _git(stage, "fast-import", "--quiet", stdin=_import_stream(tree.files, settings, message, when, parent))
    if parent is not None and _git(stage, "rev-parse", "HEAD^{tree}") == _git(stage, "rev-parse", f"{parent}^{{tree}}"):
        raise NotPublishableError(["nothing changed since the last public commit"])
    _git(stage, "reset", "-q")
    return _git(stage, "rev-parse", "HEAD")


def _scan(request: Request, stage: Path, commit: str | None, onto: PublicHistory | None) -> Report:
    settings: ScanSettings = request.config.scan
    words: Path | None = request.words or (request.repo / settings.words if settings.words else None)
    environment: dict[str, str] = dict(os.environ)
    if settings.no_words and request.words is None:
        environment.pop(WORDS_VARIABLE, None)
    elif words is None and not environment.get(WORDS_VARIABLE):
        raise ExportError(f"no private word list: name one with words in [scan], --words or {WORDS_VARIABLE}, or say words = false")
    author: list[str] = [request.config.commit.email] if request.config.commit else []
    options: Options = Options(
        preset=list(settings.presets),
        words=words,
        values_from=[request.repo / name for name in settings.values_from],
        public_value=list(settings.public_values),
        allow_email=[*author, *settings.allow_emails],
        allow=request.repo / settings.allow if settings.allow else None,
        gitleaks="gitleaks" if settings.gitleaks else None,
        repo=stage,
    )
    # A commit is scanned as git holds it, message and author included. Without one, the files are all there is.
    if commit is None:
        options.folder = [stage]
    elif onto is None or not onto.is_public:
        options.history = True
    else:
        options.range = [f"{onto.last_commit}..{commit}"]
    return run(options, environment)


def _run_checks(checks: Sequence[str], stage: Path, scratch: Path) -> None:
    """Run the project's own checks in a copy, so that nothing they write ends up in the public one."""
    if not checks:
        return
    copy: Path = scratch / "checked"
    shutil.copytree(stage, copy, symlinks=True)
    for check in checks:
        words: list[str] = shlex.split(check)
        # A path such as ./scripts/check.sh is one in the copy, not in the folder this command was started from.
        first: str = str(copy / words[0]) if words and "/" in words[0] else (words[0] if words else "")
        program: str | None = shutil.which(first) if first else None
        if program is None:
            raise ExportError(f"the check {check!r} cannot run: {words[0] if words else 'it'} was not found")
        result: subprocess.CompletedProcess[str]
        try:
            result = subprocess.run(
                [program, *words[1:]],
                cwd=copy,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")},
                timeout=CHECK_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ExportError(f"the check {check!r} was stopped after {CHECK_TIMEOUT_SECONDS} seconds") from error
        if result.returncode != 0:
            raise NotPublishableError([f"the check {check!r} failed with status {result.returncode}", *result.stdout.strip().splitlines()[-40:]])


def _check_destination(out: Path, repo: Path) -> None:
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise ExportError(f"{out} must be a new or empty folder")
    if out.resolve().is_relative_to(repo.resolve()):
        raise ExportError(f"{out} is inside the private repository; choose a folder outside it")


def export(request: Request, record: Callable[[Result], None] | None = None) -> Result:
    """Make the public copy. Raises NotPublishableError with every problem, and then nothing is at the destination.

    `record` is called once everything passed and before the copy is moved into place, so a record that fails stops the export.
    """
    top: str = Repository(request.repo).git("rev-parse", "--show-toplevel").decode("utf-8").rstrip("\n")
    request = dataclasses.replace(request, repo=Path(top))
    settings: CommitSettings | None = request.config.commit
    if request.onto is not None and settings is None:
        raise ExportError("adding to a public repository needs a [commit] table with name, email and message")
    if request.out is not None:
        _check_destination(request.out, request.repo)
    repository: Repository = Repository(request.repo)
    source: str = repository.git("rev-parse", "--verify", "--end-of-options", f"{request.revision}^{{commit}}").decode("ascii").strip()
    when: int = int(repository.git("show", "-s", "--format=%ct", source))
    tree: PublicTree = build_tree(repository, source, request.config, request.config_path)
    beside: Path | None = request.out.absolute().parent if request.out is not None else None
    if beside is not None:
        beside.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".public-tree-", dir=beside, ignore_cleanup_errors=True) as folder:
        scratch: Path = Path(folder)
        stage: Path = scratch / "tree"
        stage.mkdir()
        onto: PublicHistory | None = _start_from(request.onto.resolve(), stage) if request.onto is not None else None
        parent: str | None = onto.last_commit if onto else None
        _write(stage, tree.files)
        commit: str | None = _commit(stage, tree, settings, request.message or settings.message, when, parent) if settings else None
        scan: Report = _scan(request, stage, commit, onto)
        if not scan.ok:
            # The commit was only made for the scan, so its name would lead nowhere.
            raise NotPublishableError([str(dataclasses.replace(finding, commit=None)) for finding in scan.findings])
        _run_checks(request.config.checks, stage, scratch)
        result: Result = Result(source, tree, scan, commit)
        if record is not None:
            record(result)
        if request.out is not None:
            if request.out.exists():
                request.out.rmdir()
            stage.rename(request.out)
    return result
