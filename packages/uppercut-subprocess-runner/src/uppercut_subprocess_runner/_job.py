"""Windows job objects: the one way to find what a process started after that process has ended."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import weakref
from typing import Any

CREATE_SUSPENDED = 0x4
_ACCOUNTING = 1
_EXIT_CODE = 1


class _Accounting(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION."""

    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", ctypes.c_uint32),
        ("TotalProcesses", ctypes.c_uint32),
        ("ActiveProcesses", ctypes.c_uint32),
        ("TotalTerminatedProcesses", ctypes.c_uint32),
    ]


def _kernel32() -> Any:
    library = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    library.CreateJobObjectW.restype = ctypes.c_void_p
    library.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    library.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    library.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    library.QueryInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    library.CloseHandle.argtypes = [ctypes.c_void_p]
    return library


class Job:
    """A process and everything it starts. Closing the handle ends nothing."""

    def __init__(self, handle: int) -> None:
        self._handle = handle
        weakref.finalize(self, _kernel32().CloseHandle, handle)

    def active(self) -> int:
        """How many of its processes are still running."""
        found = _Accounting()
        size = ctypes.sizeof(found)
        if not _kernel32().QueryInformationJobObject(self._handle, _ACCOUNTING, ctypes.byref(found), size, None):
            return 0
        return int(found.ActiveProcesses)

    def terminate(self) -> bool:
        return bool(_kernel32().TerminateJobObject(self._handle, _EXIT_CODE))


_JOBS: "weakref.WeakKeyDictionary[subprocess.Popen[Any], Job]" = weakref.WeakKeyDictionary()


def job_of(process: "subprocess.Popen[Any]") -> "Job | None":
    return _JOBS.get(process)


def popen_in_job(argv: Any, kwargs: "dict[str, Any]") -> "subprocess.Popen[Any]":
    """Start a process in a job of its own. It is held still until it is in there, so it can start nothing before."""
    if sys.platform != "win32":
        raise OSError("job objects are only on Windows")
    kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_SUSPENDED
    process = subprocess.Popen(argv, **kwargs)  # noqa: S603
    handle = int(process._handle)  # type: ignore[attr-defined,unused-ignore]
    try:
        library = _kernel32()
        created = library.CreateJobObjectW(None, None)
        if created:
            job = Job(created)
            # Without a job kill_tree falls back to taskkill.
            if library.AssignProcessToJobObject(created, handle):
                _JOBS[process] = job
    finally:
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        ntdll.NtResumeProcess(handle)
    return process
