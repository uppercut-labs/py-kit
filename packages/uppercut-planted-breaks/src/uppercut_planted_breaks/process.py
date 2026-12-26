"""Running one command in a scratch copy, with everything it starts, and stopping all of it."""

from __future__ import annotations

import os
import shutil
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
        try:
            ending: Ending = _wait(process, limits, stop)
        finally:
            kill_tree(process, grace=GRACE_SECONDS)
        output.seek(0)
        return Finished(ending, process.returncode, output.read().decode("utf-8", errors="replace"))


def _program(name: str, environment: Mapping[str, str]) -> str:
    """The name as given, except on Windows, where only this finds npm.cmd under the name npm."""
    if sys.platform != "win32":
        return name
    return shutil.which(name, path=environment.get("PATH")) or name


def _wait(process: subprocess.Popen[bytes], limits: Limits, stop: threading.Event) -> Ending:
    deadline: float = time.monotonic() + limits.timeout_seconds
    while True:
        try:
            process.wait(timeout=POLL_SECONDS)
            return "exited"
        except subprocess.TimeoutExpired:
            pass
        if stop.is_set():
            return "stopped"
        if time.monotonic() > deadline:
            return "timed-out"
        if limits.memory_megabytes and _group_megabytes(process.pid) > limits.memory_megabytes:
            return "over-memory"


def _group_megabytes(group: int) -> int:
    """The memory of every process in the group. ps with these two columns is the same on Linux and macOS."""
    listed: subprocess.CompletedProcess[str] = subprocess.run(
        ["ps", "-A", "-o", "pgid=,rss="], capture_output=True, encoding="utf-8", errors="replace", check=False
    )
    rows: list[list[str]] = [line.split() for line in listed.stdout.splitlines()]
    return sum(int(row[1]) for row in rows if len(row) == 2 and row[0] == str(group)) // 1024
