"""The pre-push hook: check every commit a push would put on the remote, and install or remove the hook."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TypeAlias

from .gate import SHORT, check_commit, read_gate, say
from .repository import GateError, Repository

ZERO: Final[re.Pattern[str]] = re.compile(r"0+")
BRANCH: Final[str] = "refs/heads/"
TAG: Final[str] = "refs/tags/"
MARKER: Final[str] = "# Managed by tree-gate. Run `tree-gate uninstall` to remove it."
HOOK: Final[str] = f"""#!/bin/sh
{MARKER}
if ! command -v tree-gate >/dev/null 2>&1; then
  echo "push refused: tree-gate is not on PATH, so this repository's checks cannot run" >&2
  exit 1
fi
exec tree-gate pre-push "$@"
"""


@dataclass(frozen=True)
class Update:
    """One line git gives a pre-push hook: what goes to which name on the remote."""

    commit: str
    target: str
    before: str


def parse_updates(lines: Iterable[str]) -> list[Update]:
    """The updates of a push that bring something. A deletion brings nothing."""
    updates: list[Update] = []
    for line in filter(None, (line.strip() for line in lines)):
        parts: list[str] = line.split()
        if len(parts) != 4:
            raise GateError("pre-push reads the lines git gives a hook; run `tree-gate run` by hand instead")
        _, new, target, before = parts
        if not ZERO.fullmatch(new):
            updates.append(Update(new, target, before))
    return updates


def _base(repository: Repository, remote: str, commit: str, before: str) -> str | None:
    """What the remote already has: the branch's own last commit or, for a new branch, where it left the main one."""
    if not ZERO.fullmatch(before):
        return repository.commit(before)
    for name in ("HEAD", "main"):
        known: str | None = repository.commit(f"refs/remotes/{remote}/{name}")
        if known is not None:
            return repository.find("merge-base", known, commit)
    return None


def check_push(repository: Repository, remote: str, updates: Iterable[Update]) -> bool:
    """Whether the push may go ahead."""
    allowed: bool = True
    for update in updates:
        if not update.target.startswith((BRANCH, TAG)):
            say(f"tree-gate: {update.target} is neither a branch nor a tag; not checked")
            continue
        commit: str | None = repository.commit(update.commit)
        if commit is None:
            say(f"tree-gate: {update.target} does not point at a commit; not checked")
            continue
        is_tag: bool = update.target.startswith(TAG)
        name: str = update.target.removeprefix(BRANCH).removeprefix(TAG)
        base: str | None = None if is_tag else _base(repository, remote, commit, update.before)
        try:
            if check_commit(repository, commit, base=base, label=name):
                continue
        except GateError as error:
            # Without its gate file a commit cannot say which branches are protected, so all of them are.
            say(f"tree-gate: {error}")
            say(f"PUSH REFUSED: {name} could not be checked")
            allowed = False
            continue
        if is_tag or read_gate(repository, commit).protects(name):
            say(f"PUSH REFUSED: {commit[:SHORT]} did not pass, and {name} is protected")
            allowed = False
        else:
            say(f"tree-gate: warning: {commit[:SHORT]} did not pass; {name} is not protected, so the push goes ahead")
    return allowed


# Installing

HookState: TypeAlias = Literal["installed", "missing", "someone else's"]


def hook_path(repository: Repository) -> Path:
    """Where git looks for the pre-push hook of this repository and all its worktrees."""
    return repository.path("hooks") / "pre-push"


def hook_state(hook: Path) -> HookState:
    """Whose hook is there."""
    if not hook.exists():
        return "missing"
    return "installed" if MARKER in hook.read_text(encoding="utf-8", errors="replace").splitlines() else "someone else's"


def install(repository: Repository) -> Path:
    """Write the hook, unless it would replace one this tool did not write or reach other repositories."""
    configured: str | None = repository.find("config", "--show-scope", "--get", "core.hooksPath")
    if configured is not None and configured.split()[0] in ("global", "system"):
        raise GateError("core.hooksPath is set for every repository of this machine, so a hook there would run in all of them; set it for this one first")
    hook: Path = hook_path(repository)
    if hook_state(hook) == "someone else's":
        raise GateError(f'{hook} is there already and tree-gate did not write it; remove it, or call `tree-gate pre-push "$@"` from it')
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK, encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    return hook


def uninstall(repository: Repository) -> Path | None:
    """Remove the hook this tool wrote. Returns None when there was none."""
    hook: Path = hook_path(repository)
    state: HookState = hook_state(hook)
    if state == "someone else's":
        raise GateError(f"tree-gate did not write {hook}, so it stays")
    if state == "missing":
        return None
    hook.unlink()
    return hook
