"""Stands in for an agent CLI: records how it was started, then does what its plan says.

The plan is the JSON file named by FAKE_PLAN. The recorded output it plays back is in tests/streams, which came from
the real CLIs answering a stand-in API on loopback, with everything but the shape replaced.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Final


# What a soft stop is on this system.
SOFT_STOP: Final[int] = signal.SIGBREAK if sys.platform == "win32" else signal.SIGTERM


def _start_command(pid_file: Path) -> None:
    """Like the real ones: a shell command runs in a session of its own."""
    child: subprocess.Popen[bytes] = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pid_file.write_text(str(child.pid), encoding="utf-8")


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # The real ones use it on every system.
    plan: dict[str, object] = json.loads(Path(os.environ["FAKE_PLAN"]).read_text(encoding="utf-8"))
    record: dict[str, object] = {
        "argv": sys.argv[1:],
        "env": dict(os.environ),
        "cwd": os.getcwd(),
    }
    if plan.get("read_stdin", True):
        record["stdin"] = sys.stdin.read()
    Path(str(plan["record"])).write_text(json.dumps(record), encoding="utf-8")
    if plan.get("ignore_sigterm"):
        signal.signal(SOFT_STOP, signal.SIG_IGN)
    if "child_file" in plan:
        _start_command(Path(str(plan["child_file"])))
    if "late_child_file" in plan:
        late_child_file: Path = Path(str(plan["late_child_file"]))
        signal.signal(SOFT_STOP, lambda _signal, _frame: _start_command(late_child_file))
    sys.stderr.write(str(plan.get("stderr", "")))
    if "stream" in plan:
        sys.stdout.write(Path(str(plan["stream"])).read_text(encoding="utf-8"))
        sys.stdout.flush()
    if plan.get("flood"):
        while True:
            sys.stdout.write("x" * 65536)
    # In short steps, because Windows runs a signal's handler only between them.
    end: float = time.monotonic() + float(str(plan.get("sleep", 0)))
    while time.monotonic() < end:
        time.sleep(0.05)
    return int(str(plan.get("exit", 0)))


if __name__ == "__main__":
    sys.exit(main())
