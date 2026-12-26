"""Run gitleaks beside this scan. It knows far more kinds of token than the `secrets` preset does."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from .scanner import Finding

FOUND: Final[int] = 3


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
        str(fields.get("File", "?")),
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


def scan_commits(program: str, folder: Path, revisions: Iterable[str]) -> list[Finding]:
    """Scan the commits these revisions name."""
    return _run(program, "git", folder, ("--log-opts", " ".join(revisions)))
