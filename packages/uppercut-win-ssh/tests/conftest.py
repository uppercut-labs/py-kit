"""A machine to run scripts on, with a real PowerShell.

On macOS and Linux it is a real sshd on this machine, with a stand-in for cmd.exe. On Windows a stand-in for ssh runs the
command here, so PowerShell 7, Windows PowerShell 5.1 and cmd.exe are the real ones.
"""

from __future__ import annotations

import getpass
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest


SSHD: Final[Path] = Path("/usr/sbin/sshd")


@dataclass(frozen=True)
class SshHost:
    """How to reach it."""

    name: str
    ssh: tuple[str, ...]


def find_pwsh() -> str:
    """The folder with pwsh."""
    asked: str = os.environ.get("TEST_PWSH_DIR", "")
    found: str | None = shutil.which("pwsh", path=asked or None)
    if found is None:
        pytest.skip("needs PowerShell 7: put pwsh on PATH or its folder in TEST_PWSH_DIR")
    return str(Path(found).resolve().parent)


def wait_for_port(port: int) -> None:
    for _ in range(100):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise RuntimeError("sshd did not start")


@pytest.fixture(scope="session")
def windows(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SshHost]:
    find_pwsh()
    if sys.platform == "win32":
        here: Path = tmp_path_factory.mktemp("temp files")
        yield SshHost("windows", (sys.executable, str(Path(__file__).with_name("local_shell.py")), str(here)))
        return
    if not SSHD.exists():
        pytest.skip(f"needs {SSHD}")
    folder: Path = tmp_path_factory.mktemp("sshd")
    temporary: Path = folder / "temp files"
    commands: Path = folder / "bin"
    temporary.mkdir()
    commands.mkdir()
    # It shows what it was given and runs the lines that start with `sh `, so exit codes and input are real.
    (commands / "cmd.exe").write_text(
        '#!/bin/sh\necho "cmd $1 $2"\nod -An -c "$3" | tr -d " \\n"\necho\nexec sh -c "$(sed -n "s/^sh //p" "$3" | tr -d "\\r")"\n',
        encoding="utf-8",
    )
    (commands / "cmd.exe").chmod(0o755)
    for name in ("host_key", "user_key"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", folder / name], check=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    if os.getuid() == 0:
        Path("/run/sshd").mkdir(exist_ok=True)
    path: str = f"{commands}:{find_pwsh()}:{os.environ['PATH']}"
    settings: list[str] = [
        f"Port {port}",
        "ListenAddress 127.0.0.1",
        f"HostKey {folder / 'host_key'}",
        f"AuthorizedKeysFile {folder / 'user_key.pub'}",
        f"PidFile {folder / 'sshd.pid'}",
        "PasswordAuthentication no",
        "KbdInteractiveAuthentication no",
        "PermitRootLogin prohibit-password",
        "StrictModes no",
        "UsePAM no",
        f'SetEnv PATH="{path}" TMPDIR="{temporary}" DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1',
    ]
    (folder / "sshd_config").write_text("\n".join(settings) + "\n", encoding="utf-8")
    host_key: str = (folder / "host_key.pub").read_text(encoding="utf-8")
    (folder / "known_hosts").write_text(f"[127.0.0.1]:{port} {host_key}", encoding="utf-8")
    client: list[str] = [
        "Host windows",
        "  HostName 127.0.0.1",
        f"  Port {port}",
        f"  User {getpass.getuser()}",
        f"  IdentityFile {folder / 'user_key'}",
        "  IdentitiesOnly yes",
        "  StrictHostKeyChecking yes",
        f"  UserKnownHostsFile {folder / 'known_hosts'}",
    ]
    (folder / "ssh_config").write_text("\n".join(client) + "\n", encoding="utf-8")
    server: subprocess.Popen[bytes] = subprocess.Popen(
        [SSHD, "-D", "-e", "-f", str(folder / "sshd_config")], stderr=subprocess.DEVNULL
    )
    try:
        wait_for_port(port)
        yield SshHost("windows", ("ssh", "-F", str(folder / "ssh_config")))
    finally:
        server.terminate()
        server.wait()
