"""Run gitleaks beside this scan. It knows far more kinds of token than the `secrets` preset does."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from .content import Unread, contents
from .scanner import Finding

FOUND: Final[int] = 3
UNSAFE_IN_NAME: Final[re.Pattern[str]] = re.compile(r"[^\w.-]")
DEVICE_NAME: Final[re.Pattern[str]] = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.IGNORECASE)
"""Windows takes these for devices, so a file of this name would not be written."""


class GitleaksError(Exception):
    """gitleaks could not run, so its part of the scan did not happen."""


def find_gitleaks(wanted: str) -> str:
    """The gitleaks program: a path, or a name to look for on PATH."""
    program: str | None = shutil.which(wanted)
    if program is None:
        raise GitleaksError(f"{wanted} was not found; install gitleaks or give its path")
    return program


def _run(program: str, mode: str, folder: Path, options: Iterable[str] = ()) -> list[Finding]:
    with tempfile.TemporaryDirectory() as scratch:
        output: Path = Path(scratch) / "report.json"
        arguments: list[str] = [program, mode, *options, "--no-banner", "--redact", "--exit-code", str(FOUND), "--report-format", "json"]
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [*arguments, "--report-path", str(output), "."], cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        if result.returncode not in (0, FOUND):
            raise GitleaksError(f"gitleaks {mode} stopped with status {result.returncode}: {result.stderr.strip()[-300:]}")
        leaks: object = json.loads(output.read_text(encoding="utf-8") or "[]") if output.is_file() else []
    findings: list[Finding] = [_finding(leak) for leak in leaks] if isinstance(leaks, list) else []
    if result.returncode == FOUND and not findings:
        raise GitleaksError(f"gitleaks {mode} found something and its report could not be read")
    return findings


def _finding(leak: object) -> Finding:
    fields: dict[object, object] = leak if isinstance(leak, dict) else {}
    line: object = fields.get("StartLine")
    commit: object = fields.get("Commit")
    return Finding(
        "gitleaks",
        str(fields.get("RuleID", "unknown rule")),
        str(fields.get("File", "?")).replace(os.sep, "/"),
        line if isinstance(line, int) else None,
        commit if isinstance(commit, str) and commit else None,
    )


def scan_files(program: str, folder: Path, files: Iterable[Path]) -> list[Finding]:
    """Scan these files of a folder and no others, so that an ignored .env or node_modules beside them is left alone."""
    with tempfile.TemporaryDirectory() as scratch:
        copy: Path = Path(scratch)
        for file in files:
            if (folder / file).is_symlink() or not (folder / file).is_file():
                continue
            (copy / file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / file, copy / file)
        return _run(program, "dir", copy)


def scan_packed(program: str, file: Path) -> list[Finding]:
    """Scan one released file and, when it is packed, every file in it. gitleaks does not open archives itself."""
    labels: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as scratch:
        copy: Path = Path(scratch)
        for number, piece in enumerate(contents(file.name, file.name, file.read_bytes())):
            if isinstance(piece, Unread) or not piece.data:
                continue  # the scanner reports what is unread
            # Some gitleaks rules go by the file's own name. The folders are left out: an archive may name any place on the disk.
            name: str = UNSAFE_IN_NAME.sub("_", piece.path.replace("\\", "/").rsplit("/", 1)[-1])[-100:].rstrip(".") or "_"
            place: str = f"{number}/{'_' if DEVICE_NAME.fullmatch(name) else ''}{name}"
            (copy / place).parent.mkdir()
            (copy / place).write_bytes(piece.data)
            labels[place] = piece.label
        return [dataclasses.replace(finding, file=labels.get(finding.file, finding.file)) for finding in _run(program, "dir", copy)]


def scan_commits(program: str, folder: Path, revisions: Iterable[str]) -> list[Finding]:
    """Scan the commits these revisions name."""
    return _run(program, "git", folder, ("--log-opts", " ".join(revisions)))
