"""Kill a process together with everything it started."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Union

from ._job import Job, job_of, popen_in_job

IS_WINDOWS = os.name == "nt"

_POLL = 0.02

Target = Union["subprocess.Popen[Any]", int]


@dataclass(frozen=True)
class KillInfo:
    """What `kill_tree` did.

    method: "killpg" (POSIX process group), "job" (Windows job object), "taskkill" (Windows, for a process that
        `popen_group` did not start), "terminate" (leader only) or "none" when nothing was left to kill.
    already_exited: the tree was already gone when the call started.
    graceful: the soft signal was enough and no forced kill was needed.
    forced: SIGKILL (POSIX), or the job's end or taskkill /F (Windows), was used.
    """

    method: str
    already_exited: bool = False
    graceful: bool = False
    forced: bool = False


def popen_group_kwargs(*, no_window: bool = False) -> dict[str, Any]:
    """Popen keyword arguments that put the child in its own session or process group.

    A child started this way can be killed together with its descendants by `kill_tree`.
    `no_window` adds CREATE_NO_WINDOW on Windows and is ignored elsewhere.
    """
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if no_window:
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def popen_group(argv: Any, *, no_window: bool = False, **kwargs: Any) -> "subprocess.Popen[Any]":
    """`subprocess.Popen` with `popen_group_kwargs` applied, and on Windows in a job object of its own.

    The job lets `kill_tree` find what the process started, also after the process itself has ended.
    """
    group = popen_group_kwargs(no_window=no_window)
    if IS_WINDOWS:
        group["creationflags"] |= kwargs.get("creationflags", 0)
        return popen_in_job(argv, {**kwargs, **group})
    kwargs.update(group)
    return subprocess.Popen(argv, **kwargs)  # noqa: S603


def kill_tree(target: Target, *, grace: float = 5.0) -> KillInfo:
    """Stop a process and all of its descendants.

    POSIX: sends SIGTERM to the process group and to every descendant that moved to a group of its own (browsers
    started by automation tools do), waits up to `grace` seconds for all of them to go, then sends SIGKILL. The
    target must lead its own group (start it with `popen_group` or `start_new_session=True`).
    The calling process's own group is never signalled; a target in it raises ValueError.

    Windows: sends CTRL_BREAK_EVENT to a `Popen` started in a new process group, waits up to `grace` seconds, then
    ends the job that `popen_group` made. For any other target it runs `taskkill /F /T`, which does not reach the
    descendants of a leader that has exited.

    A `Popen` target is reaped. An integer pid is only signalled. `grace=0` skips the soft step.
    """
    if grace < 0:
        raise ValueError("grace must be zero or positive")
    if IS_WINDOWS:
        return _kill_windows(target, grace)
    return _kill_posix(target, grace)


def _pid_of(target: Target) -> "tuple[int, subprocess.Popen[Any] | None]":
    if isinstance(target, subprocess.Popen):
        return target.pid, target
    return int(target), None


def _group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Members we cannot signal (or zombies on some systems): nothing more we can do.
        return False
    return True


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _reap(proc: "subprocess.Popen[Any]") -> None:
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _process_table() -> "list[tuple[int, int, int]]":
    """(pid, parent pid, process group) of every process, from /proc where it exists and `ps` elsewhere."""
    rows = []
    if os.path.exists("/proc/self/stat"):
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    with open("/proc/%s/stat" % name, encoding="utf-8", errors="replace") as f:
                        fields = f.read().rpartition(")")[2].split()  # the command name can hold spaces
                except OSError:
                    continue
                rows.append((int(name), int(fields[1]), int(fields[2])))
        return rows
    try:
        listing = subprocess.run(  # noqa: S603
            ["ps", "-axo", "pid=,ppid=,pgid="], stdin=subprocess.DEVNULL, capture_output=True, timeout=10
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return rows
    for line in listing.splitlines():
        pid, parent, group = line.split()
        rows.append((int(pid), int(parent), int(group)))
    return rows


def _strays(pid: int, pgid: int) -> "list[int]":
    """Descendants of `pid` outside its process group, which a signal to the group does not reach."""
    children: dict[int, list[tuple[int, int]]] = {}
    for child, parent, group in _process_table():
        children.setdefault(parent, []).append((child, group))
    found, queue = [], [pid]
    while queue:
        for child, group in children.get(queue.pop(), []):
            queue.append(child)
            if group != pgid and child != os.getpid():
                found.append(child)
    return found


def _signal_each(pids: "list[int]", sig: int) -> "list[int]":
    """Signal every pid and return the ones that were still there."""
    there = []
    for pid in pids:
        try:
            os.kill(pid, sig)
            there.append(pid)
        except (ProcessLookupError, PermissionError):
            pass
    return there


def _kill_posix(target: Target, grace: float) -> KillInfo:
    pid, proc = _pid_of(target)
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        # The leader is already gone; its group id stays the same while any member lives.
        pgid = pid
    if pgid == os.getpgrp():
        raise ValueError(
            "refusing to kill the calling process's own process group; start the child with popen_group()"
        )
    if proc is not None:
        proc.poll()
    if not _group_exists(pgid):
        if proc is not None:
            _reap(proc)
        return KillInfo(method="none", already_exited=True)

    # Found before the first signal: once a parent exits, its children no longer lead back to it.
    strays = _strays(pid, pgid)
    if grace > 0:
        _signal_group(pgid, signal.SIGTERM)
        strays = _signal_each(strays, signal.SIGTERM)
        end = time.monotonic() + grace
        while True:
            if proc is not None:
                proc.poll()
            strays = _signal_each(strays, 0)
            if not strays and not _group_exists(pgid):
                if proc is not None:
                    _reap(proc)
                return KillInfo(method="killpg", graceful=True)
            if time.monotonic() >= end:
                break
            time.sleep(_POLL)
    _signal_group(pgid, signal.SIGKILL)
    _signal_each(strays, signal.SIGKILL)
    if proc is not None:
        _reap(proc)
    end = time.monotonic() + 2.0
    while _group_exists(pgid) and time.monotonic() < end:
        time.sleep(_POLL)
    return KillInfo(method="killpg", forced=True)


def _taskkill(pid: int) -> bool:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(  # noqa: S603
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _kill_job(proc: "subprocess.Popen[Any]", job: Job, grace: float) -> KillInfo:
    if not job.active():
        _reap(proc)
        return KillInfo(method="none", already_exited=True)
    if grace > 0:
        if proc.poll() is None:
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            except (OSError, ValueError, AttributeError):
                pass
        end = time.monotonic() + grace
        while time.monotonic() < end:
            if not job.active():
                _reap(proc)
                return KillInfo(method="job", graceful=True)
            time.sleep(_POLL)
    job.terminate()
    _reap(proc)
    end = time.monotonic() + 2.0
    while job.active() and time.monotonic() < end:
        time.sleep(_POLL)
    return KillInfo(method="job", forced=True)


def _kill_windows(target: Target, grace: float) -> KillInfo:
    pid, proc = _pid_of(target)
    job = None if proc is None else job_of(proc)
    if proc is not None and job is not None:
        return _kill_job(proc, job, grace)
    if proc is not None and proc.poll() is not None:
        return KillInfo(method="none", already_exited=True)
    if proc is not None and grace > 0:
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            proc.wait(timeout=grace)
            _taskkill(pid)  # sweeps any descendants that are still reachable
            return KillInfo(method="taskkill", graceful=True)
        except subprocess.TimeoutExpired:
            pass
    if not _taskkill(pid) and proc is not None:
        try:
            proc.kill()
        except OSError:
            pass
    if proc is not None:
        _reap(proc)
    return KillInfo(method="taskkill", forced=True)
