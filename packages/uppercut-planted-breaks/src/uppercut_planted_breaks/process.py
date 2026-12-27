"""Running one command in a scratch copy, with everything it starts, and stopping all of it."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TypeAlias

from uppercut_subprocess_runner import kill_tree, popen_group

from uppercut_planted_breaks.scratch import clean_environment

Ending: TypeAlias = Literal["exited", "timed-out", "over-memory", "not-started", "stopped"]

POLL_SECONDS: Final[float] = 0.5
GRACE_SECONDS: Final[float] = 2.0
MEGABYTE: Final[int] = 1024 * 1024


@dataclass(frozen=True)
class Finished:
    ending: Ending
    code: int
    output: str

    @property
    def passed(self) -> bool:
        return self.ending == "exited" and self.code == 0


@dataclass(frozen=True)
class _Listed:
    """One line of ps."""

    parent: int
    group: int
    kilobytes: int
    started: str


@dataclass(frozen=True)
class Limits:
    timeout_seconds: float
    memory_megabytes: int


def half_of_memory() -> int:
    """Half of this machine's memory in megabytes: what one check may use unless told otherwise."""
    if sys.platform == "win32":
        return 0
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // MEGABYTE // 2


def run_command(
    command: tuple[str, ...],
    folder: Path,
    env: tuple[tuple[str, str], ...],
    limits: Limits,
    stop: threading.Event,
) -> Finished:
    """Runs a command to its end, its time or memory limit, or until stop is set.

    A break can make a check loop or allocate for ever, so nothing runs without limits. Output goes to a file, so a
    server the check left behind cannot keep this waiting on a pipe, and that server is stopped too.
    """
    environment: dict[str, str] = {**clean_environment(env), "PWD": str(folder)}
    with tempfile.TemporaryFile() as output:
        try:
            process: subprocess.Popen[bytes] = popen_group(
                [_program(command[0], environment), *command[1:]],
                cwd=folder,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        except OSError as error:
            return Finished("not-started", 127, f"could not start {command[0]}: {error}")
        apart: dict[int, str] = {}
        try:
            ending: Ending = _wait(process, limits, stop, apart)
        finally:
            _stop_all(process, apart)
        output.seek(0)
        return Finished(ending, process.returncode, output.read().decode("utf-8", errors="replace"))


def _program(name: str, environment: Mapping[str, str]) -> str:
    """The name as given, except on Windows, where only this finds npm.cmd under the name npm."""
    if sys.platform != "win32":
        return name
    return shutil.which(name, path=environment.get("PATH")) or name


def _wait(process: subprocess.Popen[bytes], limits: Limits, stop: threading.Event, apart: dict[int, str]) -> Ending:
    """Waits for the end, and notes in apart what moved out of the command's group while it ran."""
    deadline: float = time.monotonic() + limits.timeout_seconds
    while True:
        try:
            process.wait(timeout=POLL_SECONDS)
            return "exited"
        except subprocess.TimeoutExpired:
            pass
        listed: dict[int, _Listed] = _listed()
        apart.update(_apart(process.pid, listed))
        if stop.is_set():
            return "stopped"
        if time.monotonic() > deadline:
            return "timed-out"
        if limits.memory_megabytes and _megabytes(process.pid, listed) > limits.memory_megabytes:
            return "over-memory"


def _listed() -> dict[int, _Listed]:
    """Every process on this machine by its number. ps with these columns is the same on Linux and macOS."""
    if sys.platform == "win32":
        return {}
    listed: subprocess.CompletedProcess[str] = subprocess.run(
        ["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "rss=", "-o", "lstart="],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    rows: list[list[str]] = [line.split(maxsplit=4) for line in listed.stdout.splitlines()]
    return {int(row[0]): _Listed(int(row[1]), int(row[2]), int(row[3]), row[4]) for row in rows if len(row) == 5}


def _started_by(root: int, listed: dict[int, _Listed]) -> set[int]:
    """The processes of root's group, and the ones it started that moved to a group of their own, as browsers do."""
    found: set[int] = {number for number, process in listed.items() if number == root or process.group == root}
    while True:
        more: set[int] = {number for number, process in listed.items() if process.parent in found} - found
        if not more:
            return found
        found |= more


def _apart(root: int, listed: dict[int, _Listed]) -> dict[int, str]:
    """The ones that a signal to root's group does not reach, with their start times."""
    return {number: listed[number].started for number in _started_by(root, listed) if listed[number].group != root}


def _megabytes(root: int, listed: dict[int, _Listed]) -> int:
    return sum(listed[number].kilobytes for number in _started_by(root, listed)) // 1024


def _stop_all(process: subprocess.Popen[bytes], apart: dict[int, str]) -> None:
    """Stops the command, its group, and what left that group. On Windows a job holds all of them."""
    if sys.platform == "win32":
        kill_tree(process, grace=GRACE_SECONDS)
        return
    # Looked up before anything ends, because a process whose parent is gone no longer says who started it.
    apart.update(_apart(process.pid, _listed()))
    deadline: float = time.monotonic() + GRACE_SECONDS
    _signal(_still_there(apart), signal.SIGTERM)
    kill_tree(process, grace=GRACE_SECONDS)
    while _still_there(apart) and time.monotonic() < deadline:
        time.sleep(0.02)
    _signal(_still_there(apart), signal.SIGKILL)


def _still_there(apart: dict[int, str]) -> list[int]:
    """Those still running. A number with another start time belongs to a stranger by now."""
    if not apart:
        return []
    listed: dict[int, _Listed] = _listed()
    return [number for number, started in apart.items() if number in listed and listed[number].started == started]


def _signal(numbers: list[int], sent: signal.Signals) -> None:
    for number in numbers:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(number, sent)
