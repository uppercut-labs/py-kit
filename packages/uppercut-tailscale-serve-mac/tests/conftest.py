"""The tests run against a stand-in for the tailscale CLI."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from uppercut_tailscale_serve_mac import Tailscale

HOST: Final[str] = "machine.tailnet.example"


def web(paths: Mapping[str, str], port: int = 443) -> dict[str, object]:
    """A Serve configuration in the shape of `tailscale serve status --json`."""
    return {
        "TCP": {str(port): {"HTTPS": True}},
        "Web": {f"{HOST}:{port}": {"Handlers": {mount: {"Proxy": target} for mount, target in paths.items()}}},
    }


@dataclass(frozen=True)
class Machine:
    """One node with a Serve configuration, reached through a program that writes down how it was called."""

    folder: Path

    @property
    def cli(self) -> Tailscale:
        return Tailscale(executable=str(self.folder / "tailscale"), timeout_seconds=10)

    def _serve(self, *arguments: str, text: str = "") -> str:
        done: subprocess.CompletedProcess[str] = subprocess.run(
            [str(self.folder / "program"), "serve", *arguments], input=text, capture_output=True, text=True, check=True
        )
        return done.stdout

    def load(self, config: Mapping[str, object]) -> None:
        self._serve("set-raw", text=json.dumps(config))

    def config(self) -> dict[str, object]:
        config: object = json.loads(self._serve("status", "--json"))
        assert isinstance(config, dict)
        return config

    @contextmanager
    def in_a_terminal(self, command: str, port: int) -> Iterator[None]:
        """While `tailscale serve` or `tailscale funnel` runs in a terminal, without --bg."""
        part: dict[str, object] = web({"/": "http://127.0.0.1:5000"}, port)
        if command == "funnel":
            part["AllowFunnel"] = {f"{HOST}:{port}": True}
        self.load({**self.config(), "Foreground": {"37ebc7f897853ee0": part}})
        yield

    def changes(self) -> list[str]:
        """How the program was called, without the calls that only read."""
        log: Path = self.folder / "calls"
        calls: list[str] = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return [call for call in calls if call not in ("serve status --json", "status --json --peers=false")]

    def break_it(self, fault: str) -> None:
        self._write_program(fault)

    def _write_program(self, fault: str = "") -> None:
        stand_in: str = shlex.quote(str(Path(__file__).with_name("stand_in_tailscale.py")))
        state: str = shlex.quote(str(self.folder / "state.json"))
        command: str = f"STAND_IN_FAULT={shlex.quote(fault)} STAND_IN_STATE={state} exec {shlex.quote(sys.executable)} {stand_in}"
        for name, log in (("program", ""), ("tailscale", f'echo "$*" >>{shlex.quote(str(self.folder / "calls"))}\n')):
            path: Path = self.folder / name
            path.write_text(f'#!/bin/sh\n{log}{command} "$@"\n', encoding="utf-8")
            path.chmod(0o755)

    def set_up(self) -> None:
        self._write_program()
        self.load({})


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    monkeypatch.setenv("HOME", str(tmp_path))
    here: Machine = Machine(tmp_path)
    here.set_up()
    return here
