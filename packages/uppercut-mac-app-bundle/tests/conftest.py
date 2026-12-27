from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest
from PIL import Image
from uppercut_mac_app_bundle.cli import main

from .machos import ON_A_MAC, link, llvm

# The package is for a Mac. With stand-ins and LLVM its tests run on Linux too.
collect_ignore_glob: list[str] = ["test_*.py"] if sys.platform == "win32" else []
STAND_IN: Final[Path] = Path(__file__).parent / "stand_in" / "mac_tool.py"
TOOLS: Final[tuple[str, ...]] = ("codesign", "ditto", "hdiutil", "xcrun", "sips", "iconutil", "xattr")


@dataclass(frozen=True)
class Mac:
    """The stand-ins for the Mac's tools: what they were asked, and how they should behave."""

    folder: Path

    def calls(self, tool: str) -> list[list[str]]:
        file: Path = self.folder / "calls"
        lines: list[str] = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        calls: list[list[str]] = [json.loads(line) for line in lines]
        return [call[1:] for call in calls if call[0] == tool]

    def signed(self) -> list[str]:
        """The names of the signed items, in order."""
        return [Path(call[-1]).name for call in self.calls("codesign") if "--sign" in call]

    def switch(self, name: str, value: str = "") -> None:
        (self.folder / name).write_text(value, encoding="utf-8")


@pytest.fixture
def mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mac:
    folder: Path = tmp_path / "stand-in"
    programs: Path = folder / "bin"
    programs.mkdir(parents=True)
    for tool in TOOLS:
        program: Path = programs / tool
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{STAND_IN}" {tool} "$@"\n', encoding="utf-8")
        program.chmod(0o755)
    if not ON_A_MAC:
        (programs / "install_name_tool").symlink_to(llvm("llvm-install-name-tool"))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STAND_IN", str(folder))
    return Mac(folder)


@dataclass(frozen=True)
class Built:
    """A program that needs two libraries, the way a Homebrew build leaves them."""

    program: Path
    helper: Path
    wave: Path
    tone: Path
    icon: Path


@pytest.fixture(scope="session")
def shared_build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder: Path = tmp_path_factory.mktemp("build")
    # The library's file has its full version in the name, and links lead to it, as Homebrew does.
    tone: Path = link(
        folder / "Cellar" / "libtone.1.2.dylib",
        "int tone(void) { return 1; }",
        macos="14.2",
        install_name="@rpath/libtone.1.dylib",
    )
    (folder / "opt").mkdir()
    (folder / "opt" / "libtone.1.dylib").symlink_to(tone)
    wave: Path = link(
        folder / "opt" / "libband.dylib",
        "int tone(void); int wave(void) { return tone() + 1; }",
        install_name=str(folder / "opt" / "libband.dylib"),
        libraries=[folder / "opt" / "libtone.1.dylib"],
        search_paths=["@loader_path"],
    )
    link(
        folder / "bin" / "player",
        'int wave(void); int puts(const char *); int main(void) { puts("playing"); return wave() - 2; }',
        libraries=[wave],
        search_paths=[str(folder / "opt"), "@executable_path/../Frameworks"],
    )
    link(folder / "bin" / "player-cli", "int main(void) { return 0; }")
    Image.linear_gradient("L").resize((1024, 1024)).convert("RGBA").save(folder / "icon.png")
    return folder


@pytest.fixture
def built(shared_build: Path) -> Built:
    return Built(
        shared_build / "bin" / "player",
        shared_build / "bin" / "player-cli",
        shared_build / "opt" / "libband.dylib",
        shared_build / "opt" / "libtone.1.dylib",
        shared_build / "icon.png",
    )


@dataclass(frozen=True)
class Outcome:
    status: int
    out: str
    err: str


class Command:
    """The command line, run in this process."""

    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self._capsys: pytest.CaptureFixture[str] = capsys

    def __call__(self, *arguments: str | Path) -> Outcome:
        try:
            status: int = main([str(argument) for argument in arguments])
        except SystemExit as stop:
            status = stop.code if isinstance(stop.code, int) else 1
        out, err = self._capsys.readouterr()
        return Outcome(status, out, err)


@pytest.fixture
def run(capsys: pytest.CaptureFixture[str]) -> Command:
    return Command(capsys)


def build_arguments(built: Built, out: Path, *more: str | Path) -> Sequence[str | Path]:
    """The smallest build that works, with `more` options after it."""
    words: list[str | Path] = ["build", "--name", "Player", "--id", "com.example.player", "--version", "1.2.0"]
    return [*words, "--binary", built.program, "--libraries", "--out", out, *more]


def copy_app(app: Path, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copytree(app, folder / app.name, symlinks=True))
