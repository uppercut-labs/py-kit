"""The phone's side of the adb protocol, so that the real `adb` can talk to a stand-in phone.

Written from the protocol's own description in the Android source, `packages/modules/adb`:
`protocol.txt`, `SERVICES.TXT` and `shell_protocol.h`. Commands run in a real `sh`.
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import threading
from collections.abc import Callable
from typing import IO, Final, TypeAlias

CONNECT: Final[int] = 0x4E584E43
OPEN: Final[int] = 0x4E45504F
OKAY: Final[int] = 0x59414B4F
WRITE: Final[int] = 0x45545257
CLOSE: Final[int] = 0x45534C43
VERSION: Final[int] = 0x01000001
LARGEST: Final[int] = 256 * 1024
STDOUT: Final[int] = 1
STDERR: Final[int] = 2
EXIT: Final[int] = 3

RunShell: TypeAlias = Callable[[str], "subprocess.Popen[bytes]"]


class PhoneDaemon:
    """Listens on a free port of this computer until `close`."""

    def __init__(self, model: str, run_shell: RunShell) -> None:
        self._model: str = model
        self._run_shell: RunShell = run_shell
        self._server: socket.socket = socket.create_server(("127.0.0.1", 0))
        self._links: list[socket.socket] = []
        self.port: int = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._server.close()
        self.drop_links()

    def drop_links(self) -> None:
        """What happens when the phone leaves the network."""
        for link in self._links:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            link.close()
        self._links.clear()

    def _accept(self) -> None:
        while True:
            try:
                link, _address = self._server.accept()
            except OSError:
                return
            self._links.append(link)
            threading.Thread(
                target=_Link(link, self._model, self._run_shell).serve, daemon=True
            ).start()


class _Stream:
    """One command that adb opened."""

    def __init__(self, link: _Link, number: int, peer: int, command: str, framed: bool) -> None:
        self._link: _Link = link
        self._number: int = number
        self._peer: int = peer
        self._framed: bool = framed
        self._may_send: threading.Semaphore = threading.Semaphore(0)
        self._process: subprocess.Popen[bytes] = link.run_shell(command)
        self._waiting: bytes = b""
        threading.Thread(target=self._pump, daemon=True).start()

    def acknowledged(self) -> None:
        self._may_send.release()

    def received(self, data: bytes) -> None:
        assert self._process.stdin is not None
        try:
            if not self._framed:
                self._process.stdin.write(data)
                self._process.stdin.flush()
                return
            self._waiting += data
            while len(self._waiting) >= 5:
                kind, size = struct.unpack_from("<BI", self._waiting)
                if len(self._waiting) < 5 + size:
                    return
                if kind == 0:
                    self._process.stdin.write(self._waiting[5 : 5 + size])
                    self._process.stdin.flush()
                elif kind == 4:
                    self._process.stdin.close()
                self._waiting = self._waiting[5 + size :]
        except (BrokenPipeError, ValueError):
            pass

    def _pump(self) -> None:
        assert self._process.stdout is not None
        assert self._process.stderr is not None
        lock: threading.Lock = threading.Lock()

        def forward(source: IO[bytes], kind: int) -> None:
            while data := os.read(source.fileno(), LARGEST // 4):
                with lock:
                    self._send(kind, data)

        errors: threading.Thread = threading.Thread(
            target=forward, args=(self._process.stderr, STDERR), daemon=True
        )
        errors.start()
        forward(self._process.stdout, STDOUT)
        errors.join()
        status: int = self._process.wait()
        if self._framed:
            self._send(EXIT, bytes([status & 0xFF]))
        self._link.send(CLOSE, self._number, self._peer)

    def _send(self, kind: int, data: bytes) -> None:
        framed: bytes = struct.pack("<BI", kind, len(data)) + data if self._framed else data
        self._link.send(WRITE, self._number, self._peer, framed)
        self._may_send.acquire(timeout=30)


class _Link:
    """One connection from an adb server."""

    def __init__(self, link: socket.socket, model: str, run_shell: RunShell) -> None:
        self._socket: socket.socket = link
        self._model: str = model
        self._streams: dict[int, _Stream] = {}
        self._lock: threading.Lock = threading.Lock()
        self.run_shell: RunShell = run_shell

    def send(self, command: int, first: int, second: int, data: bytes = b"") -> None:
        header: bytes = struct.pack(
            "<IIIIII", command, first, second, len(data), sum(data), command ^ 0xFFFFFFFF
        )
        with self._lock:
            try:
                self._socket.sendall(header + data)
            except OSError:
                pass

    def serve(self) -> None:
        number: int = 0
        while header := self._read(24):
            command, first, second, size, _checksum, _magic = struct.unpack("<IIIIII", header)
            data: bytes = self._read(size) if size else b""
            if command == CONNECT:
                name: str = f"ro.product.name=stand_in;ro.product.model={self._model};ro.product.device=stand_in;"
                self.send(
                    CONNECT, VERSION, LARGEST, f"device::{name}features=shell_v2,cmd".encode()
                )
            elif command == OPEN:
                service: str = data.rstrip(b"\x00").decode()
                kind, _colon, line = service.partition(":")
                if kind.split(",")[0] not in ("shell", "exec"):
                    self.send(CLOSE, 0, first)
                    continue
                number += 1
                self.send(OKAY, number, first)
                self._streams[number] = _Stream(self, number, first, line, "v2" in kind.split(","))
            elif command == WRITE:
                self.send(OKAY, second, first)
                self._streams[second].received(data)
            elif command == OKAY:
                self._streams[second].acknowledged()

    def _read(self, size: int) -> bytes:
        data: bytes = b""
        while len(data) < size:
            try:
                part: bytes = self._socket.recv(size - len(data))
            except OSError:
                return b""
            if not part:
                return b""
            data += part
        return data
