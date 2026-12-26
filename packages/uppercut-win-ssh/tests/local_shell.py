"""Stands in for ssh on Windows: `local_shell.py TEMP [ssh options] HOST COMMAND` runs the command on this machine.

It goes through cmd.exe, the shell an OpenSSH Server on Windows starts unless told otherwise, so everything past the
connection is real.
"""

from __future__ import annotations

import os
import subprocess
import sys


def main() -> int:
    temporary: str = sys.argv[1]
    done: subprocess.CompletedProcess[bytes] = subprocess.run(
        f"cmd.exe /d /c {sys.argv[-1]}",
        input=sys.stdin.buffer.read(),
        capture_output=True,
        env={**os.environ, "TMP": temporary, "TEMP": temporary},
        check=False,
    )
    sys.stdout.buffer.write(done.stdout)
    sys.stderr.buffer.write(done.stderr)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
