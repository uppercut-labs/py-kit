"""A stand-in for ffmpeg, for what the real one does not do on request."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


def fake_ffmpeg(folder: Path, body: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Puts a program called ffmpeg first on PATH. `body` is Python, with `sys` at hand."""
    folder.mkdir(exist_ok=True)
    program: Path = folder / "fake_ffmpeg.py"
    program.write_text(f"import sys\n{body}\n", encoding="utf-8")
    if os.name == "nt":
        (folder / "ffmpeg.cmd").write_text(f'@"{sys.executable}" "{program}" %*\n', encoding="utf-8")
    else:
        script: Path = folder / "ffmpeg"
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{program}" "$@"\n', encoding="utf-8")
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
