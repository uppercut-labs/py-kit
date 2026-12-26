"""Starting the CLI, reading it while it runs, and stopping everything it started."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final, Literal, TypeAlias

from uppercut_subprocess_runner import kill_tree, popen_group

StopReason: TypeAlias = Literal["timed-out", "cancelled", "output-limit"]

POLL_SECONDS: Final[float] = 0.05
READ_BYTES: Final[int] = 65536
PIPE_CLOSE_SECONDS: Final[float] = 5.0
STOP_POLL_SECONDS: Final[float] = 0.2


@dataclass(frozen=True)
class ProcessOutcome:
    stdout: bytes
    stderr: bytes
    exit_code: int
    stop_reason: StopReason | None


@dataclass
class _Capture:
    """What the reader threads have collected. Only they write to it, under the lock."""

    limit: int
    on_line: Callable[[str], None] | None
    stream_file: IO[bytes] | None
    lock: threading.Lock = field(default_factory=threading.Lock)
    chunks: Mapping[str, bytearray] = field(default_factory=lambda: {"stdout": bytearray(), "stderr": bytearray()})
    pending_line: bytes = b""
    over_limit: bool = False
    callback_error: Exception | None = None

    def add(self, name: str, chunk: bytes) -> None:
        with self.lock:
            room: int = self.limit - sum(len(kept) for kept in self.chunks.values())
            self.chunks[name].extend(chunk[: max(room, 0)])
            if len(chunk) > room:
                self.over_limit = True
            if name != "stdout":
                return
            if self.stream_file is not None:
                # Written as it arrives, so a machine that goes down still leaves what was said.
                self.stream_file.write(chunk)
                self.stream_file.flush()
            if self.on_line is not None and self.callback_error is None:
                self._hand_out_lines(chunk, self.on_line)

    def _hand_out_lines(self, chunk: bytes, on_line: Callable[[str], None]) -> None:
        lines: list[bytes] = (self.pending_line + chunk).split(b"\n")
        self.pending_line = lines.pop()
        self._call(lines, on_line)

    def finish(self) -> None:
        """Hands out a last line that has no line break."""
        with self.lock:
            if self.on_line is not None and self.callback_error is None and self.pending_line:
                self._call([self.pending_line], self.on_line)

    def _call(self, lines: Sequence[bytes], on_line: Callable[[str], None]) -> None:
        try:
            for line in lines:
                on_line(line.decode("utf-8", "replace"))
        except Exception as error:  # Raised again on the caller's thread once the run has been stopped.
            self.callback_error = error


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdin: bytes,
    timeout_seconds: float,
    grace_seconds: float,
    max_output_bytes: int,
    cancel: threading.Event | None,
    on_line: Callable[[str], None] | None,
    stream_file: IO[bytes] | None,
) -> ProcessOutcome:
    """Runs `argv` to its end or stops it. Raises OSError when it cannot start.

    Whatever ends the wait, an exception from this thread included, nothing that the CLI started is left running
    after a stop.
    """
    capture: _Capture = _Capture(limit=max_output_bytes, on_line=on_line, stream_file=stream_file)
    deadline: float = time.monotonic() + timeout_seconds
    process: subprocess.Popen[bytes] = popen_group(
        list(argv),
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    threads: list[threading.Thread] = [
        threading.Thread(target=_feed, args=(process.stdin, stdin), daemon=True),
        threading.Thread(target=_drain, args=(process.stdout, "stdout", capture), daemon=True),
        threading.Thread(target=_drain, args=(process.stderr, "stderr", capture), daemon=True),
    ]
    for thread in threads:
        thread.start()
    reason: StopReason | None = None
    try:
        while process.poll() is None:
            if cancel is not None and cancel.is_set():
                reason = "cancelled"
            elif capture.over_limit:
                reason = "output-limit"
            elif time.monotonic() >= deadline:
                reason = "timed-out"
            if reason is not None or capture.callback_error is not None:
                break
            time.sleep(POLL_SECONDS)
    except BaseException:
        stop_everything(process, grace_seconds)
        raise
    if process.poll() is None:
        stop_everything(process, grace_seconds)
    _close_pipes(process, threads)
    capture.finish()
    if capture.callback_error is not None:
        raise capture.callback_error
    if reason is None and capture.over_limit:
        reason = "output-limit"
    return ProcessOutcome(
        stdout=bytes(capture.chunks["stdout"]),
        stderr=bytes(capture.chunks["stderr"]),
        exit_code=process.wait(),
        stop_reason=reason,
    )


def stop_everything(process: subprocess.Popen[bytes], grace_seconds: float) -> None:
    """Stops the CLI and every process below it, those in sessions of their own included.

    These CLIs start each shell command in a session of its own, where a signal to the CLI's process group does not
    reach it. Asked to stop, they end those commands themselves, which is why the soft signal comes first. When they
    are killed instead, the commands live on, so every one seen up to the kill is ended here.
    """
    if os.name == "nt":
        kill_tree(process, grace=grace_seconds)  # The job it runs in holds everything it started.
        return
    below: dict[int, str] = dict(_descendants(process.pid, {}))
    deadline: float = time.monotonic() + grace_seconds
    running: bool = grace_seconds > 0 and _signal_group(process, signal.SIGTERM)
    while running and time.monotonic() < deadline:
        time.sleep(STOP_POLL_SECONDS)
        # A CLI that is still winding down can start another command, so look again each time.
        below.update(_descendants(process.pid, below))
        running = _signal_group(process, 0)
    if _signal_group(process, signal.SIGSTOP):
        # Frozen, it can start nothing between this last look and the kill.
        below.update(_descendants(process.pid, below))
    kill_tree(process, grace=0)
    left: Mapping[int, str] = _process_starts(below)
    for pid, started in left.items():
        if below[pid] == started:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                continue  # Gone in the meantime, or no longer ours to stop.


def _signal_group(process: subprocess.Popen[bytes], number: int) -> bool:
    """Signals the CLI's process group and says whether anything is left in it. 0 only asks."""
    process.poll()  # A finished leader that nobody has waited for would still count as running.
    try:
        os.killpg(process.pid, number)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _process_table() -> Mapping[int, tuple[int, str]]:
    """Parent and start time of every process, by id."""
    try:
        listing: subprocess.CompletedProcess[str] = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,lstart="],
            capture_output=True,
            text=True,
            check=True,
            encoding="utf-8",
        )
    except (OSError, subprocess.CalledProcessError):
        return {}  # A system without a full ps: the soft signal is all there is.
    table: dict[int, tuple[int, str]] = {}
    for line in listing.stdout.splitlines():
        parts: list[str] = line.split(None, 2)
        if len(parts) == 3:
            table[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return table


def _descendants(root: int, known: Mapping[int, str]) -> Mapping[int, str]:
    """Start time of every process below `root` or below one of `known`, by id.

    A command whose parent has ended is no longer below `root`, which is why the known ones are followed too. The
    start time tells a reused id apart.
    """
    if os.name == "nt":
        return {}
    table: Mapping[int, tuple[int, str]] = _process_table()
    children: dict[int, list[int]] = {}
    for pid, (parent, _) in table.items():
        children.setdefault(parent, []).append(pid)
    found: dict[int, str] = {}
    waiting: list[int] = list(children.get(root, []))
    for pid, started in known.items():
        if pid in table and table[pid][1] == started:
            waiting.extend(children.get(pid, []))
    while waiting:
        pid = waiting.pop()
        found[pid] = table[pid][1]
        waiting.extend(children.get(pid, []))
    return found


def _process_starts(pids: Mapping[int, str]) -> Mapping[int, str]:
    if not pids:
        return {}
    table: Mapping[int, tuple[int, str]] = _process_table()
    return {pid: table[pid][1] for pid in pids if pid in table}


def _feed(pipe: IO[bytes] | None, data: bytes) -> None:
    if pipe is None:
        return
    try:
        with pipe:
            pipe.write(data)
    except OSError:
        return  # The CLI closed its stdin early; its exit code and stderr say why.


def _drain(pipe: IO[bytes] | None, name: str, capture: _Capture) -> None:
    if pipe is None:
        return
    try:
        while chunk := pipe.read(READ_BYTES):
            capture.add(name, chunk)
    except (OSError, ValueError):
        return  # The pipe was closed under us after a stop.


def _close_pipes(process: subprocess.Popen[bytes], threads: Sequence[threading.Thread]) -> None:
    """Waits for the readers, and ends what still holds the pipes open once the CLI itself is gone."""
    closing: float = time.monotonic() + PIPE_CLOSE_SECONDS
    for thread in threads:
        thread.join(max(closing - time.monotonic(), 0))
    if any(thread.is_alive() for thread in threads):
        kill_tree(process, grace=0)
        for thread in threads:
            thread.join(1)
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
