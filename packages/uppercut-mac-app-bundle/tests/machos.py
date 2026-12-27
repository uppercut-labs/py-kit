"""Real Mach-O files for the tests: clang makes them on a Mac, and clang with LLVM's ld64.lld anywhere else."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

ON_A_MAC: Final[bool] = sys.platform == "darwin"
_SYSTEM: Final[str] = """--- !tapi-tbd
tbd-version: 4
targets: [ arm64-macos, x86_64-macos ]
install-name: '/usr/lib/libSystem.B.dylib'
exports:
  - targets: [ arm64-macos, x86_64-macos ]
    symbols: [ _puts, dyld_stub_binder ]
...
"""


def llvm(name: str) -> str:
    """One of LLVM's tools, which a computer that is not a Mac needs for these tests."""
    found: str | None = shutil.which(name)
    for folder in sorted(Path("/usr/lib").glob("llvm-*/bin"), reverse=True):
        found = found or shutil.which(name, path=str(folder))
    if found is None:
        pytest.skip(f"needs {name}: apt install clang lld llvm")
    return found


def link(
    output: Path,
    code: str,
    *,
    macos: str = "13.0",
    architecture: str = "arm64",
    install_name: str | None = None,
    libraries: Sequence[Path] = (),
    search_paths: Sequence[str] = (),
) -> Path:
    """Compile `code` into a program, or into a library when it gets an install name."""
    output.parent.mkdir(parents=True, exist_ok=True)
    source: Path = output.with_name(f"{output.name}.c")
    built: Path = output.with_name(f"{output.name}.o")
    source.write_text(code, encoding="utf-8")
    target: str = f"{architecture}-apple-macos{macos}"
    subprocess.run(["clang" if ON_A_MAC else llvm("clang"), "-target", target, "-c", str(source), "-o", str(built)], check=True)
    options: list[str] = [str(built), *map(str, libraries), "-o", str(output)]
    linker: list[str] = ["-headerpad_max_install_names"]
    for path in search_paths:
        linker += ["-rpath", path]
    if install_name is not None:
        linker += ["-dylib", "-install_name", install_name]
    if ON_A_MAC:
        passed: list[str] = [f"-Wl,{word}" for word in linker if word != "-dylib"]
        kind: list[str] = ["-dynamiclib"] if install_name is not None else []
        subprocess.run(["clang", "-target", target, *kind, *passed, *options], check=True)
    else:
        stub: Path = output.with_name("libSystem.tbd")
        stub.write_text(_SYSTEM, encoding="utf-8")
        version: list[str] = ["-arch", architecture, "-platform_version", "macos", macos, macos]
        subprocess.run(
            [llvm("ld64.lld"), *version, *linker, *options, str(stub)], check=True, stderr=subprocess.DEVNULL
        )
    for leftover in (source, built, output.with_name("libSystem.tbd")):
        leftover.unlink(missing_ok=True)
    return output


def universal(output: Path, parts: Sequence[Path]) -> Path:
    tool: str = "lipo" if ON_A_MAC else llvm("llvm-lipo")
    subprocess.run([tool, "-create", *map(str, parts), "-output", str(output)], check=True)
    return output


def links_seen_by_otool(path: Path) -> list[str]:
    """What the usual tool says a file links, its own name included."""
    tool: str = "otool" if ON_A_MAC else llvm("llvm-otool")
    text: str = subprocess.run([tool, "-L", str(path)], check=True, capture_output=True, text=True).stdout
    return [line.strip().split(" (")[0] for line in text.splitlines() if line.startswith("\t")]
