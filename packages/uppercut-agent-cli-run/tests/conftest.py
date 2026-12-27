from __future__ import annotations

import ensurepip
import io
import json
import os
import signal
import sys
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Final

import pytest

from uppercut_agent_cli_run import AgentRun, CliName, run_agent

HERE: Final[Path] = Path(__file__).parent
STREAMS: Final[Path] = HERE / "streams"


@dataclass(frozen=True)
class FakeCli:
    """A folder with the four commands in it, and the plan they follow."""

    bin_dir: Path
    plan_file: Path
    record_file: Path
    work: Path

    def plan(self, **plan: object) -> None:
        stream: object = plan.get("stream")
        if isinstance(stream, str):
            plan["stream"] = str(STREAMS / f"{stream}.jsonl")
        self.plan_file.write_text(json.dumps({"record": str(self.record_file), **plan}), encoding="utf-8")

    @property
    def env(self) -> dict[str, str]:
        path: str = os.pathsep.join((str(self.bin_dir), os.environ["PATH"]))
        return {**os.environ, "PATH": path, "FAKE_PLAN": str(self.plan_file)}

    @property
    def record(self) -> Mapping[str, object]:
        value: object = json.loads(self.record_file.read_text(encoding="utf-8"))
        assert isinstance(value, dict)
        return value

    @property
    def argv(self) -> list[str]:
        value: object = self.record["argv"]
        assert isinstance(value, list)
        return [str(argument) for argument in value]


def write_launcher(path: Path) -> Path:
    """A command that runs fake_cli.py: a shell script, or on Windows an .exe made the way pip makes its own."""
    if os.name != "nt":
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_cli.py"}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
        return path
    wheel: Path = next((Path(ensurepip.__file__).parent / "_bundled").glob("pip-*.whl"))
    with zipfile.ZipFile(wheel) as pip:
        stub: bytes = pip.read("pip/_vendor/distlib/t64.exe")
    script: io.BytesIO = io.BytesIO()
    with zipfile.ZipFile(script, "w") as packed:
        packed.write(HERE / "fake_cli.py", "__main__.py")
    program: Path = path.with_suffix(".exe")
    program.write_bytes(stub + f'#!"{sys.executable}"\r\n'.encode() + script.getvalue())
    return program


@pytest.fixture(autouse=True)
def hangup_is_heard() -> Iterator[None]:
    """A shell without a terminal can start everything with SIGHUP ignored, and every child inherits that."""
    if sys.platform == "win32":
        yield
        return
    before: signal.Handlers | int | Callable[[int, FrameType | None], object] | None = signal.signal(signal.SIGHUP, signal.SIG_DFL)
    yield
    signal.signal(signal.SIGHUP, before)


@pytest.fixture
def fake(tmp_path: Path) -> FakeCli:
    bin_dir: Path = tmp_path / "bin"
    work: Path = tmp_path / "work"
    bin_dir.mkdir()
    work.mkdir()
    for name in ("claude", "codex", "grok", "agy"):
        write_launcher(bin_dir / name)
    return FakeCli(
        bin_dir=bin_dir,
        plan_file=tmp_path / "plan.json",
        record_file=tmp_path / "record.json",
        work=work,
    )


@pytest.fixture
def run_fake(fake: FakeCli) -> Callable[[CliName], AgentRun]:
    def run(cli: CliName) -> AgentRun:
        return run_agent(
            cli,
            "say hi",
            model="model-x",
            effort="low",
            timeout_seconds=30,
            cwd=fake.work,
            env=fake.env,
        )

    return run
