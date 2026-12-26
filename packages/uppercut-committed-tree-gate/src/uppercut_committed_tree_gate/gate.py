"""Run the steps of a commit's own gate file in a clean checkout of that commit."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

from uppercut_subprocess_runner import kill_tree, popen_group

from .config import GATE_FILE, ConfigError, Gate, Step, parse_gate
from .repository import GateError, Repository, clean_checkout

RECORD_VERSION: Final[str] = "1"
"""Part of the name a pass is remembered under, so that a change in how the gate works makes every commit run again."""

SHORT: Final[int] = 12


def say(text: str) -> None:
    """Print progress. It goes to stderr, since git reads a push's stdout in some modes."""
    print(text, file=sys.stderr, flush=True)


@dataclass(frozen=True)
class Plan:
    """Which steps a commit needs, and why the others are left out."""

    run: tuple[Step, ...]
    unchanged: tuple[Step, ...]
    absent: tuple[Step, ...]


def read_gate(repository: Repository, commit: str) -> Gate:
    """The gate file as the commit holds it."""
    text: str | None = repository.find("show", f"{commit}:{GATE_FILE}")
    if text is None:
        raise GateError(f"commit {commit[:SHORT]} has no {GATE_FILE}, so there is nothing to check it with")
    try:
        return parse_gate(text)
    except ConfigError as error:
        raise GateError(f"{GATE_FILE} in commit {commit[:SHORT]}: {error}") from error


def plan(repository: Repository, commit: str, base: str | None, gate: Gate) -> Plan:
    """Sort the steps. A step with `if_changed` runs whenever there is nothing to compare the commit with."""
    run: list[Step] = []
    unchanged: list[Step] = []
    absent: list[Step] = []
    for step in gate.steps:
        if step.if_exists is not None and repository.find("cat-file", "-e", f"{commit}:{step.if_exists.rstrip('/')}") is None:
            absent.append(step)
        elif step.if_changed and base is not None and repository.ask("diff", "--quiet", "--no-ext-diff", base, commit, "--", *step.if_changed):
            unchanged.append(step)
        else:
            run.append(step)
    return Plan(tuple(run), tuple(unchanged), tuple(absent))


def _record(repository: Repository, commit: str, steps: Plan) -> Path:
    """The file whose presence says that these steps passed on this commit."""
    names: str = "\0".join((RECORD_VERSION, *(step.name for step in steps.run)))
    return repository.common_folder() / "tree-gate" / f"{commit}.{hashlib.sha256(names.encode()).hexdigest()[:SHORT]}"


def _wait(process: subprocess.Popen[bytes], seconds: float) -> int | None:
    """The status, or None when the time is up. In short waits, because Windows notices Ctrl+C only between them."""
    deadline: float = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(subprocess.TimeoutExpired):
            return process.wait(timeout=0.2)
    return process.poll()


def _run_step(step: Step, folder: Path, environment: Mapping[str, str]) -> bool:
    """Run one step and print its output only when it fails."""
    first: str = step.command[0]
    # A path such as ./scripts/check.sh is one in the checkout, not in the folder the push was started from.
    program: str | None = shutil.which(str(folder / first) if "/" in first else first, path=environment.get("PATH"))
    if program is None:
        say(f"  FAIL  {step.name}: {first} was not found, or cannot be run")
        return False
    started: float = time.monotonic()
    with tempfile.TemporaryFile() as output:
        with popen_group(
            [program, *step.command[1:]], cwd=folder, env=environment, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT
        ) as process:
            try:
                status: int | None = _wait(process, step.timeout_seconds)
            finally:
                # Also when the step itself is done: a server it left running would keep the checkout busy.
                kill_tree(process, grace=0)
        problem: str | None = f"status {status}" if status else None
        if status is None:
            problem = f"stopped after {step.timeout_seconds} seconds"
        took: str = f"{time.monotonic() - started:.1f}s"
        if problem is None:
            say(f"  ok    {step.name} ({took})")
            return True
        say(f"  FAIL  {step.name} ({took}): {problem}")
        _copy(output)
    return False


def _copy(output: IO[bytes]) -> None:
    output.seek(0)
    for line in output:
        say("        " + line.decode("utf-8", "replace").rstrip())


def check_commit(repository: Repository, commit: str, *, base: str | None = None, fresh: bool = False, label: str = "") -> bool:
    """Run a commit's own steps on it. Raises GateError when they could not be run at all."""
    gate: Gate = read_gate(repository, commit)
    steps: Plan = plan(repository, commit, base, gate)
    name: str = f"{label + ' ' if label else ''}{commit[:SHORT]}"
    if not steps.run:
        if not steps.unchanged:
            raise GateError(f"no step applies to {name}, so nothing was checked")
        say(f"tree-gate: {name}: no step is needed, since nothing they watch changed")
        return True
    record: Path = _record(repository, commit, steps)
    if record.is_file() and not fresh:
        say(f"tree-gate: {name}: these steps already passed on this commit")
        return True
    say(f"tree-gate: {name}: running {len(steps.run)} of {len(gate.steps)} steps in a clean checkout")
    if commit == repository.commit("HEAD") and repository.git("status", "--porcelain", "--untracked-files=normal"):
        say("  note  your folder has changes that are not in this commit; they are not part of the check")
    if repository.find("cat-file", "-e", f"{commit}:.gitmodules") is not None:
        say("  note  submodules are not checked out")
    for step in steps.absent:
        say(f"  skip  {step.name}: the commit has no {step.if_exists}")
    for step in steps.unchanged:
        say(f"  skip  {step.name}: nothing it watches changed")
    environment: dict[str, str] = {
        **repository.step_environment(os.environ),
        "TREE_GATE_COMMIT": commit,
        "TREE_GATE_BASE": base or "",
    }
    with clean_checkout(repository, commit, gate.share) as folder:
        for step in steps.run:
            if not _run_step(step, folder, environment):
                return False
    record.parent.mkdir(exist_ok=True)
    record.touch()
    return True
