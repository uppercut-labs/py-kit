"""The rules, and checking one workflow file against them."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from .document import Mapping, Scalar, Sequence, Value, WorkflowError, names, read_workflow, scalars
from .runners import Runner, find_runners

Visibility: TypeAlias = Literal["public", "private"]

RULES: Final[dict[str, str]] = {
    "hosted-in-private": "a private repository uses no GitHub-hosted runner, except for a trusted npm upload",
    "larger-runner": "no repository uses a larger runner, because GitHub bills it everywhere",
    "self-hosted-in-public": "a public repository uses no self-hosted runner: a stranger's pull request could run",
    "unknown-runner": "the file says which runner a job gets",
    "pinned-action": "an action is pinned to a full commit, with its version in a comment",
    "checkout-token": "checkout does not leave the token behind",
    "permissions": "the workflow has contents: read and nothing more, and a job that needs more asks for it itself",
    "time-limit": "every job has timeout-minutes",
    "cancel-old-runs": "a new push to a pull request cancels the run before it",
    "pull-request-target": "no workflow starts on pull_request_target",
    "secret-in-check": "a workflow that pull requests start uses no secret",
    "schedule": "nothing runs on a schedule",
    "allow-reason": "an exception names a rule and gives a reason",
    "unreadable": "the file is a workflow",
}

COMMIT: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}")
DIGEST: Final[re.Pattern[str]] = re.compile(r"sha256:[0-9a-f]{64}")
VERSION_COMMENT: Final[re.Pattern[str]] = re.compile(r"\s#\s*\S*\d")
SECRET: Final[re.Pattern[str]] = re.compile(r"\bsecrets(?:\.(\w+)|\s*\[|\b(?=\s*[,)}]))")
ALLOW: Final[re.Pattern[str]] = re.compile(r"#\s*actions-policy:\s*allow\s+([\w-]+)\s*,?\s*(.*)$")
NEVER: Final[re.Pattern[str]] = re.compile(r"(?:\$\{\{\s*)?false(?:\s*\}\})?")


@dataclass(frozen=True)
class Finding:
    rule: str
    line: int
    message: str


def check_workflow(text: str, visibility: Visibility) -> tuple[Finding, ...]:
    """What a workflow file breaks, by line. Empty when it keeps every rule."""
    try:
        workflow: Mapping = read_workflow(text)
        jobs: Value | None = workflow.get("jobs")
        if not isinstance(jobs, Mapping) or not jobs.entries:
            raise WorkflowError("not a workflow: it has no jobs", workflow.line)
    except WorkflowError as error:
        return (Finding("unreadable", error.line, str(error)),)
    lines: list[str] = text.splitlines()
    allowed, mistakes = _read_exceptions(lines)
    findings: list[Finding] = [*mistakes, *_check_triggers(workflow), *_check_permissions(workflow, jobs)]
    for name, job in jobs.entries:
        if not isinstance(job, Mapping):
            findings.append(Finding("unreadable", name.line, f"the job {name.text} is not a mapping"))
            continue
        findings += _check_runner(name, job, visibility, _uploads_to_npm(workflow, job))
        findings += _check_steps(job, lines)
        if job.get("uses") is None and job.get("timeout-minutes") is None:
            findings.append(Finding("time-limit", name.line, f"the job {name.text} has no timeout-minutes"))
    kept: set[Finding] = {finding for finding in findings if (finding.rule, finding.line) not in allowed}
    return tuple(sorted(kept, key=lambda finding: (finding.line, finding.rule, finding.message)))


def _read_exceptions(lines: list[str]) -> tuple[set[tuple[str, int]], list[Finding]]:
    """The (rule, line) pairs that a comment allows, on its own line or the next, and the comments that are wrong."""
    allowed: set[tuple[str, int]] = set()
    mistakes: list[Finding] = []
    for number, line in enumerate(lines, start=1):
        comment: re.Match[str] | None = ALLOW.search(line)
        if comment is None:
            continue
        rule, reason = comment.group(1), comment.group(2).strip()
        if rule not in RULES:
            mistakes.append(Finding("allow-reason", number, f"there is no rule named {rule}"))
        elif not reason:
            mistakes.append(Finding("allow-reason", number, f"say why {rule} is allowed here"))
        else:
            allowed |= {(rule, number), (rule, number + 1)}
    return allowed, mistakes


def _check_triggers(workflow: Mapping) -> Iterator[Finding]:
    triggers: Value | None = workflow.get("on")
    if triggers is None:
        yield Finding("unreadable", workflow.line, "the workflow has no 'on', so nothing starts it")
        return
    started_by: tuple[str, ...] = names(triggers)
    if "pull_request_target" in started_by:
        line: int = _line_of(triggers, "pull_request_target")
        yield Finding(
            "pull-request-target", line, "a fork's pull request would run with this repository's token and secrets"
        )
    if "schedule" in started_by:
        yield Finding("schedule", _line_of(triggers, "schedule"), "the workflow runs on a schedule")
    if "pull_request" not in started_by:
        return
    if not _cancels_old_runs(workflow):
        yield Finding(
            "cancel-old-runs",
            _line_of(triggers, "pull_request"),
            "pull requests start this, and no concurrency group with cancel-in-progress ends the run before",
        )
    for scalar in scalars(workflow):
        for secret in SECRET.finditer(scalar.text) if "${{" in scalar.text else ():
            if secret.group(1) != "GITHUB_TOKEN":
                named: str = f"the secret {secret.group(1)}" if secret.group(1) else "the repository's secrets"
                yield Finding("secret-in-check", scalar.line, f"pull requests start this, and it uses {named}")
    jobs: Value | None = workflow.get("jobs")
    for _, job in jobs.entries if isinstance(jobs, Mapping) else ():
        handed: Value | None = job.get("secrets") if isinstance(job, Mapping) else None
        if isinstance(handed, Scalar) and handed.text.strip() == "inherit":
            yield Finding(
                "secret-in-check",
                handed.line,
                "pull requests start this, and it hands every secret to the workflow it calls",
            )


def _cancels_old_runs(workflow: Mapping) -> bool:
    concurrency: Value | None = workflow.get("concurrency")
    if isinstance(concurrency, Mapping):
        cancel: Value | None = concurrency.get("cancel-in-progress")
        return isinstance(cancel, Scalar) and not NEVER.fullmatch(cancel.text.strip())
    jobs: Value | None = workflow.get("jobs")
    bodies: list[Value] = [job for _, job in jobs.entries] if isinstance(jobs, Mapping) else []
    # A job can have a group of its own. Then every job needs one.
    return bool(bodies) and all(
        isinstance(job, Mapping) and "concurrency" in names(job) and _cancels_old_runs(job) for job in bodies
    )


def _check_permissions(workflow: Mapping, jobs: Mapping) -> Iterator[Finding]:
    permissions: Value | None = workflow.get("permissions")
    if permissions is None:
        bare: list[Scalar] = [
            name for name, job in jobs.entries if isinstance(job, Mapping) and job.get("permissions") is None
        ]
        if bare:
            yield Finding(
                "permissions", workflow.line, "no top-level permissions, so the token gets the repository's default"
            )
    elif isinstance(permissions, Mapping):
        for name, level in permissions.entries:
            granted: str = level.text if isinstance(level, Scalar) else "?"
            if granted != "none" and (name.text, granted) != ("contents", "read"):
                yield Finding(
                    "permissions", name.line, f"every job gets {name.text}: {granted}. Move it to the job that needs it"
                )
    elif isinstance(permissions, Scalar) and permissions.text:
        yield Finding("permissions", permissions.line, f"every job gets {permissions.text}. Name what is needed")
    for job_name, job in jobs.entries:
        asked: Value | None = job.get("permissions") if isinstance(job, Mapping) else None
        if isinstance(asked, Scalar) and asked.text:
            yield Finding("permissions", asked.line, f"the job {job_name.text} gets {asked.text}. Name what it needs")


def _check_runner(name: Scalar, job: Mapping, visibility: Visibility, uploads_to_npm: bool) -> Iterator[Finding]:
    condition: Value | None = job.get("if")
    if isinstance(condition, Scalar) and NEVER.fullmatch(condition.text.strip()):
        return
    called: Value | None = job.get("uses")
    if isinstance(called, Scalar):
        if not called.text.startswith("./"):
            yield Finding("unknown-runner", called.line, f"{called.text} picks the runner in another repository")
        return
    runners: tuple[Runner, ...] = find_runners(job)
    if not runners:
        yield Finding("unknown-runner", name.line, f"the job {name.text} has no runs-on")
    for runner in runners:
        if runner.kind == "unknown":
            yield Finding(
                "unknown-runner",
                runner.line,
                f"{runner.label} is not a standard GitHub label, and nothing says self-hosted",
            )
        elif runner.kind == "larger":
            yield Finding("larger-runner", runner.line, f"{runner.label} is a larger runner")
        elif runner.kind == "standard" and visibility == "private" and not uploads_to_npm:
            yield Finding(
                "hosted-in-private", runner.line, f"{runner.label} is GitHub's, and this repository is private"
            )
        elif runner.kind == "self-hosted" and visibility == "public":
            yield Finding(
                "self-hosted-in-public",
                runner.line,
                f"{runner.label} is our own machine, and this repository is public",
            )


def _uploads_to_npm(workflow: Mapping, job: Mapping) -> bool:
    """npm takes a trusted upload only from GitHub's machines, so that one job may use them in a private repository."""
    permissions: Value | None = job.get("permissions") or workflow.get("permissions")
    token: Value | None = permissions.get("id-token") if isinstance(permissions, Mapping) else None
    steps: Value | None = job.get("steps")
    publishes: bool = steps is not None and any("npm publish" in scalar.text for scalar in scalars(steps))
    return publishes and isinstance(token, Scalar) and token.text == "write"


def _check_steps(job: Mapping, lines: list[str]) -> Iterator[Finding]:
    called: Value | None = job.get("uses")
    if isinstance(called, Scalar):
        yield from _check_pin(called, lines)
    steps: Value | None = job.get("steps")
    for step in steps.items if isinstance(steps, Sequence) else ():
        action: Value | None = step.get("uses") if isinstance(step, Mapping) else None
        if not isinstance(step, Mapping) or not isinstance(action, Scalar):
            continue
        yield from _check_pin(action, lines)
        if action.text.split("@")[0].lower() == "actions/checkout":
            inputs: Value | None = step.get("with")
            keep: Value | None = inputs.get("persist-credentials") if isinstance(inputs, Mapping) else None
            if not isinstance(keep, Scalar) or keep.text.lower() != "false":
                yield Finding("checkout-token", action.line, "checkout has no persist-credentials: false")


def _check_pin(action: Scalar, lines: list[str]) -> Iterator[Finding]:
    if action.text.startswith("./"):
        return
    name, _, version = action.text.partition("@")
    pattern: re.Pattern[str] = DIGEST if name.startswith("docker://") else COMMIT
    if not pattern.fullmatch(version):
        yield Finding("pinned-action", action.line, f"{action.text} is not pinned to a commit")
    elif not VERSION_COMMENT.search(lines[action.line - 1]):
        yield Finding("pinned-action", action.line, f"{name} is pinned, but no comment says which version that is")


def _line_of(value: Value, name: str) -> int:
    if isinstance(value, Mapping):
        return next(key.line for key, _ in value.entries if key.text == name)
    if isinstance(value, Sequence):
        return next(item.line for item in value.items if isinstance(item, Scalar) and item.text == name)
    return value.line
