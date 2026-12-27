"""A Mac with simulators that exist only in a file, and the command run against it as a real process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

# The package is for a Mac. The stand-in for simctl lets its tests run on Linux too.
collect_ignore_glob: list[str] = ["test_*.py"] if sys.platform == "win32" else []
TYPE: Final[str] = "com.apple.CoreSimulator.SimDeviceType."
RUNTIME: Final[str] = "com.apple.CoreSimulator.SimRuntime."


def runtime(system: str, version: str, models: dict[str, str], ending: str = "", available: bool = True) -> dict[str, object]:
    """An entry of `simctl list runtimes -j`. `models` has each model's name with its family."""
    return {
        "identifier": f"{RUNTIME}{system}-{version.replace('.', '-')}{ending}",
        "name": f"{system} {version}",
        "platform": system,
        "version": version,
        "buildversion": "24A434",
        "isAvailable": available,
        "supportedDeviceTypes": [
            {"name": name, "identifier": TYPE + name.replace(" ", "-").replace("(", "").replace(")", ""), "productFamily": family}
            for name, family in models.items()
        ],
    }


PHONES: Final[dict[str, str]] = {"iPhone 17": "iPhone", "iPhone 17 Pro": "iPhone", "iPad Pro 13-inch (M5)": "iPad"}
RUNTIMES: Final[list[dict[str, object]]] = [
    runtime("iOS", "26.10", PHONES),
    runtime("iOS", "26.9", PHONES),
    runtime("iOS", "27.1", {"iPhone 18 Pro": "iPhone"}, ending="-iPhone19-4"),
    runtime("tvOS", "26.4", {"Apple TV 4K (3rd generation)": "Apple TV"}),
    runtime("watchOS", "26.4", {"Apple Watch Series 11 (46mm)": "Apple Watch"}),
]


@dataclass(frozen=True)
class Mac:
    """The pretend Mac, and the pool on it."""

    folder: Path
    environment: Mapping[str, str]

    def state(self) -> dict[str, list[dict[str, object]]]:
        """What the simulators are like now."""
        found: dict[str, list[dict[str, object]]] = json.loads((self.folder / "state.json").read_text(encoding="utf-8"))
        return found

    def device(self, name: str) -> dict[str, object]:
        """The one simulator with this name."""
        matching: list[dict[str, object]] = [device for device in self.state()["devices"] if device["name"] == name]
        assert len(matching) == 1, matching
        return matching[0]

    def names(self) -> list[object]:
        """Every simulator's name."""
        return [device["name"] for device in self.state()["devices"]]

    def change(self, **values: object) -> None:
        """Changes the pretend Mac's own switches."""
        (self.folder / "state.json").write_text(json.dumps({**self.state(), **values}), encoding="utf-8")

    def add(self, name: str, model: str = "iPhone-17", system: str = "iOS-26-10", udid: str = "0B1C2D3E-0000-4000-8000-000000000001") -> str:
        """A simulator that somebody made by hand."""
        device: dict[str, object] = {"udid": udid, "name": name, "state": "Shutdown", "settings": {}, "boots": 0, "erased": 0}
        self.change(devices=[*self.state()["devices"], {**device, "deviceTypeIdentifier": TYPE + model, "runtime": RUNTIME + system}])
        return udid

    def calls(self) -> str:
        """Every simctl call so far."""
        file: Path = self.folder / "calls.txt"
        return file.read_text(encoding="utf-8") if file.exists() else ""

    def start(self, *arguments: str) -> subprocess.Popen[str]:
        """Starts the command and does not wait."""
        return subprocess.Popen(
            [sys.executable, "-m", "uppercut_simulator_pool", *arguments], env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )

    def pool(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Runs the command to its end."""
        return subprocess.run(
            [sys.executable, "-m", "uppercut_simulator_pool", *arguments], env=self.environment, capture_output=True, text=True, timeout=60, check=False
        )


def wait_for(condition: Callable[[], bool], what: str) -> None:
    """Waits up to 20 seconds."""
    give_up: float = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < give_up, f"never happened: {what}"
        time.sleep(0.02)


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    """A Mac without simulators."""
    folder: Path = tmp_path / "mac"
    programs: Path = tmp_path / "bin"
    programs.mkdir()
    folder.mkdir()
    defaults: dict[str, str] = {"appearance": "light", "content_size": "medium", "increase_contrast": "disabled"}
    state: dict[str, object] = {
        "runtimes": RUNTIMES,
        "devices": [],
        "pairs": {},
        "fail": [],
        "hidden_lists": 0,
        "boot_seconds": 0,
        "create_seconds": 0,
        "ui_defaults": defaults,
    }
    (folder / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (programs / "xcrun").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_simctl.py")}" "$@"\n', encoding="utf-8")
    (programs / "xcrun").chmod(0o755)
    environment: dict[str, str] = {
        **os.environ,
        "PATH": f"{programs}:{os.environ['PATH']}",
        "FAKE_SIMCTL": str(folder),
        "SIMULATOR_POOL_HOME": str(tmp_path / "pool"),
        "PYTHONPATH": str(Path(__file__).parents[1] / "src"),
    }
    return Mac(folder, environment)
