"""Running a list of breaks: the clean copy first, then one copy for each break."""

from __future__ import annotations

import re
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TypeAlias, TypeVar

from uppercut_planted_breaks.breaklist import Break, BreakList, Check, StaleEditError, SystemName, apply_edit
from uppercut_planted_breaks.process import Finished, Limits, half_of_memory, run_command
from uppercut_planted_breaks.scratch import PREFIX, Project, copy_into, find_project, project_files, scratch_copy

Verdict: TypeAlias = Literal["caught", "survived", "wrong reason", "vague", "stale", "not judged", "skipped"]

T = TypeVar("T")

TAIL_LINES: Final[int] = 12
LINE_LENGTH: Final[int] = 200


class CleanCheckError(Exception):
    """A check already fails with nothing broken, so its failure proves nothing about a break."""


@dataclass(frozen=True)
class Outcome:
    name: str
    verdict: Verdict
    detail: str


@dataclass(frozen=True)
class Ran:
    """A check's run, or the setup step that ended it early."""

    command: tuple[str, ...]
    is_check: bool
    finished: Finished


def current_system() -> SystemName:
    if sys.platform == "win32":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def run_breaks(
    listed: BreakList,
    *,
    jobs: int = 1,
    memory_megabytes: int | None = None,
    report: Callable[[Outcome], None] = lambda outcome: None,
) -> list[Outcome]:
    """Judges every break that applies to this system, in the order of the list.

    Raises CleanCheckError when a check fails on the untouched copy, before anything is broken. An interrupt stops
    every running command and removes every copy before it is raised again.
    """
    project: Project = find_project(listed.root, listed.link, listed.copy)
    memory: int = half_of_memory() if memory_megabytes is None else memory_megabytes
    system: SystemName = current_system()
    active: list[Break] = [planted for planted in listed.breaks if system in planted.systems]
    checks: list[Check] = list(dict.fromkeys(planted.check for planted in active))

    with stoppable_pool(jobs) as (pool, stop):

        def run_clean(check: Check) -> Ran:
            with scratch_copy(project) as folder:
                return run_check(check, folder, memory, stop)

        def judge(planted: Break, clean_output: str) -> Outcome:
            if planted.expect.search(clean_output):
                detail: str = (
                    f"the check says {planted.expect.pattern!r} when it passes too; expect words only a failure has"
                )
                return Outcome(planted.name, "vague", detail)
            with scratch_copy(project) as folder:
                try:
                    for edit in planted.edits:
                        apply_edit(folder, edit)
                except StaleEditError as error:
                    return Outcome(planted.name, "stale", str(error))
                return _judged(planted, run_check(planted.check, folder, memory, stop))

        # All at once when there are several jobs, so a check that only fails under load is found here.
        clean: dict[Check, str] = {}
        for check, started in [(check, pool.submit(run_clean, check)) for check in checks]:
            ran: Ran = finished(started)
            if not (ran.is_check and ran.finished.passed):
                raise CleanCheckError(f"{_ending(ran)} with nothing broken:\n{tail(ran.finished.output)}")
            clean[check] = ran.finished.output
        futures: dict[str, Future[Outcome]] = {
            planted.name: pool.submit(judge, planted, clean[planted.check]) for planted in active
        }
        outcomes: list[Outcome] = []
        for planted in listed.breaks:
            outcome: Outcome = (
                finished(futures[planted.name])
                if planted.name in futures
                else Outcome(planted.name, "skipped", f"for {', '.join(planted.systems)}; this is {system}")
            )
            report(outcome)
            outcomes.append(outcome)
        return outcomes


def find_stale(listed: BreakList) -> list[Outcome]:
    """Makes every edit on copies of the edited files alone and runs nothing: quick enough for every commit."""
    project: Project = find_project(listed.root)
    files: frozenset[str] = frozenset(project_files(project))
    stale: list[Outcome] = []
    for planted in listed.breaks:
        with tempfile.TemporaryDirectory(prefix=PREFIX) as holder:
            for name in {edit.file for edit in planted.edits}:
                if name in files or any(name.startswith(f"{folder}/") for folder in listed.copy):
                    copy_into(project.root / name, Path(holder) / name)
            try:
                for edit in planted.edits:
                    apply_edit(Path(holder), edit)
            except StaleEditError as error:
                stale.append(Outcome(planted.name, "stale", str(error)))
    return stale


def run_check(check: Check, folder: Path, memory_megabytes: int, stop: threading.Event) -> Ran:
    """Runs the setup steps and then the check, ending at the first setup step that fails."""
    limits: Limits = Limits(check.timeout_seconds, memory_megabytes)
    for step in check.setup:
        prepared: Finished = run_command(step, folder, check.env, limits, stop)
        if not prepared.passed:
            return Ran(step, False, prepared)
    return Ran(check.command, True, run_command(check.command, folder, check.env, limits, stop))


@contextmanager
def stoppable_pool(jobs: int) -> Iterator[tuple[ThreadPoolExecutor, threading.Event]]:
    """Worker threads that end their commands and tidy up as soon as the block is left early."""
    stop: threading.Event = threading.Event()
    pool: ThreadPoolExecutor = ThreadPoolExecutor(max_workers=jobs)
    try:
        yield pool, stop
    finally:
        stop.set()
        pool.shutdown(wait=True, cancel_futures=True)


def finished(future: Future[T]) -> T:
    """The future's result. It looks up often, because on Windows a thread that only waits does not notice Ctrl+C."""
    while not wait([future], timeout=0.2).done:
        pass
    return future.result()


def tail(output: str) -> str:
    lines: list[str] = [line.rstrip()[:LINE_LENGTH] for line in output.splitlines() if line.strip()]
    return "\n".join(f"    {line}" for line in lines[-TAIL_LINES:]) or "    (it printed nothing)"


def _judged(planted: Break, ran: Ran) -> Outcome:
    output: str = ran.finished.output
    if not ran.is_check or ran.finished.ending != "exited":
        return Outcome(planted.name, "not judged", f"{_ending(ran)}\n{tail(output)}")
    if ran.finished.code == 0:
        return Outcome(planted.name, "survived", f"{' '.join(ran.command)} passed with the break in place")
    found: re.Match[str] | None = planted.expect.search(output)
    if found is None:
        said: str = f"{_ending(ran)}, but never said {planted.expect.pattern!r}\n{tail(output)}"
        return Outcome(planted.name, "wrong reason", said)
    start: int = output.rfind("\n", 0, found.start()) + 1
    return Outcome(planted.name, "caught", output[start:].splitlines()[0].strip()[:LINE_LENGTH])


def _ending(ran: Ran) -> str:
    what: str = f"{'' if ran.is_check else 'the setup step '}{' '.join(ran.command)}"
    match ran.finished.ending:
        case "exited":
            return f"{what} failed with exit code {ran.finished.code}"
        case "timed-out":
            return f"{what} ran out of time and was stopped"
        case "over-memory":
            return f"{what} used more memory than it may and was stopped"
        case "not-started":
            return f"{what} could not start"
        case "stopped":
            return f"{what} was stopped"
