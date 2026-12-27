"""Reading the shared cases and setting up what they describe."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

CASES: Final[Path] = Path(__file__).parent / "cases"


def load(name: str) -> dict[str, object]:
    data: object = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def cases(name: str) -> list[dict[str, object]]:
    listed: object = load(name)["cases"]
    assert isinstance(listed, list) and listed
    return listed


def receipt_with(changes: object) -> dict[str, object]:
    """shape.json's base with each dotted field replaced."""
    receipt: object = copy.deepcopy(load("shape")["base"])
    assert isinstance(receipt, dict) and isinstance(changes, dict)
    for dotted, value in changes.items():
        *parents, last = dotted.split(".")
        holder: object = receipt
        for name in parents:
            holder = holder[int(name)] if isinstance(holder, list) else holder[name]  # type: ignore[index] # raw JSON
        holder[last] = value  # type: ignore[index] # raw JSON
    return receipt


def git(folder: Path, *arguments: str) -> str:
    identity: list[str] = ["-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    env: dict[str, str] = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return subprocess.run(
        ["git", *identity, *arguments], cwd=folder, env=env, capture_output=True, encoding="utf-8", check=True
    ).stdout


def build_repository(folder: Path, steps: object) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    assert isinstance(steps, list)
    for step in steps:
        match step:
            case {"write": str(name), "text": str(text)}:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_bytes(text.encode("utf-8"))
            case {"remove": str(name)}:
                (folder / name).unlink()
            case {"link": str(name), "to": str(target)}:
                (folder / name).symlink_to(target)
            case {"config": [str(name), str(value)]}:
                git(folder, "config", name, value)
            case {"git": [*words]}:
                git(folder, *(str(word) for word in words))
            case {"stage": True}:
                git(folder, "add", "-A")
            case {"commit": True}:
                git(folder, "add", "-A")
                git(folder, "commit", "-q", "-m", "state")
            case {"removeRepository": True}:
                shutil.rmtree(folder / ".git")
            case _:
                raise AssertionError(f"unknown step {step}")
