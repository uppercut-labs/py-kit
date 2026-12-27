"""Runs a job's command in a process group of its own, passes signals on, and leaves nothing of it running."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from types import FrameType
from typing import Final

ENDING_SIGNALS: Final[tuple[signal.Signals, ...]] = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
GRACE_SECONDS: Final[int] = 20
LOOK_SECONDS: Final[float] = 0.1


class Stopped(BaseException):
    """A signal asked the pool to end. Like KeyboardInterrupt, it is no ordinary error."""

    def __init__(self, number: int) -> None:
        """Keeps which signal it was."""
        super().__init__(number)
        self.number: Final[int] = number


class Signals:
    """Turns ending signals into Stopped, until `ignore` is called: giving a simulator back must not be cut short."""

    def __init__(self) -> None:
        """Changes nothing yet."""
        self._heard: bool = True

    def ignore(self) -> None:
        """From here on, signals do nothing."""
        self._heard = False

    def _hear(self, number: int, _frame: FrameType | None) -> None:
        if self._heard:
            self._heard = False
            raise Stopped(number)

    @contextmanager
    def watched(self) -> Iterator[None]:
        """Listens until the block ends, and then sets what Python starts with."""
        for number in ENDING_SIGNALS:
            signal.signal(number, self._hear)
        try:
            yield
        finally:
            for number in ENDING_SIGNALS:
                signal.signal(number, signal.default_int_handler if number == signal.SIGINT else signal.SIG_DFL)


def run(command: Sequence[str], environment: Mapping[str, str], handles: Sequence[int]) -> int:
    """The command's exit code. `handles` are the locks: the command holds them too, so they stay taken while it lives."""
    try:
        process: subprocess.Popen[bytes] = subprocess.Popen(
            list(command),
            env={**os.environ, **environment},
            pass_fds=tuple(handles),
            start_new_session=True,
            stdin=subprocess.DEVNULL if sys.stdin is None or sys.stdin.isatty() else None,
        )
    except OSError as error:
        print(f"simulator-pool: cannot run {command[0]}: {error.strerror}", file=sys.stderr)
        return 127 if isinstance(error, FileNotFoundError) else 126
    try:
        code: int = process.wait()
    except Stopped as stopped:
        _signal_group(process.pid, stopped.number)
        _wait(process, GRACE_SECONDS)
        raise
    finally:
        _end_group(process)
    return 128 - code if code < 0 else code


def _wait(process: subprocess.Popen[bytes], seconds: float) -> None:
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """Ends what the command left running, because it could still be using the simulator."""
    if not _signal_group(process.pid, signal.SIGTERM):
        return
    give_up: float = time.monotonic() + GRACE_SECONDS / 4
    while time.monotonic() < give_up and _signal_group(process.pid, 0):
        process.poll()
        time.sleep(LOOK_SECONDS)
    _signal_group(process.pid, signal.SIGKILL)
    _wait(process, GRACE_SECONDS)


def _signal_group(group: int, number: int) -> bool:
    """Whether there was still something in the group. macOS answers "not permitted" when only ended processes are left."""
    try:
        os.killpg(group, number)
    except (ProcessLookupError, PermissionError):
        return False
    return True
