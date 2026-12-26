"""Writing a receipt around a run: start_run before it, finish after it."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from uppercut_run_receipt.receipt import (
    FileRecord,
    Receipt,
    ReceiptError,
    hash_file,
    json_text,
    parse_receipt,
    path_order,
    receipt_json,
)
from uppercut_run_receipt.source import read_source

SYSTEMS: Final[dict[str, str]] = {"darwin": "macos", "win32": "windows"}
ARCHITECTURES: Final[dict[str, str]] = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}


@dataclass(frozen=True)
class StartedRun:
    """What was true before the run. Call finish once, when the outputs are written."""

    file: Path
    root: Path
    # Everything known before the run. finish fills in the rest.
    draft: Receipt
    started_seconds: float

    def finish(self, *, passed: bool, outputs: Sequence[Path | str] = (), details: object = None) -> Receipt:
        """Hashes the outputs and writes the receipt in one step, so a half-written one is never seen.

        An output is a file or a folder of files, and must be in the receipt's own folder so the two move together.
        details is any JSON value; home folders and the project's path are taken out of it.
        """
        folder: Path = self.file.parent.resolve()
        records: dict[str, FileRecord] = {}
        for path in _all_files(outputs):
            real: Path = path.resolve()
            if real == folder / self.file.name:
                continue
            if not real.is_relative_to(folder):
                raise ReceiptError(f"output {path} is not in the receipt's folder {folder}")
            name: str = real.relative_to(folder).as_posix()
            records[name] = FileRecord(name, *hash_file(real))
        places: list[tuple[str, str]] = _places(self.root)
        receipt: Receipt = replace(
            self.draft,
            seconds=round(time.monotonic() - self.started_seconds, 3),
            outputs=tuple(records[name] for name in sorted(records, key=path_order)),
            passed=passed,
            details_json=None if details is None else json_text(_scrub_all(details, places), "result.details"),
        )
        _write_whole(self.file, json.dumps(_checked_json(receipt), indent=2, ensure_ascii=False) + "\n")
        return receipt


def start_run(
    file: Path,
    run: str,
    *,
    root: Path,
    paths: Sequence[str] = (),
    command: Sequence[str] | None = None,
    tools: Mapping[str, str | Sequence[str]] | None = None,
    inputs: Sequence[Path | str] = (),
) -> StartedRun:
    """Records the code, tools and inputs before a run changes anything.

    It removes an earlier receipt at file, so a run that is stopped leaves none that looks like its own. A tool's
    version is a text, or the command that prints it.
    """
    file.unlink(missing_ok=True)
    real_root: Path = root.resolve()
    places: list[tuple[str, str]] = _places(real_root)
    records: dict[str, FileRecord] = {}
    for path in _all_files(inputs):
        real: Path = path.resolve()
        is_outside: bool = not real.is_relative_to(real_root)
        name: str = real.name if is_outside else real.relative_to(real_root).as_posix()
        if name in records:
            raise ReceiptError(f"two inputs would both be called {name}")
        records[name] = FileRecord(name, *hash_file(real), is_outside)
    versions: dict[str, str] = {"python": platform.python_version()}
    for name, version in (tools or {}).items():
        versions[name] = version if isinstance(version, str) else _tool_version(name, version)
    draft: Receipt = Receipt(
        run=run,
        started_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        seconds=0.0,
        command=None if command is None else tuple(scrub(word, places) for word in command),
        source=read_source(real_root, tuple(paths)),
        system=SYSTEMS.get(sys.platform, sys.platform),
        arch=ARCHITECTURES.get(platform.machine().lower(), platform.machine().lower() or "unknown"),
        tools=tuple((name, scrub(version, places)) for name, version in versions.items()),
        inputs=tuple(records[name] for name in sorted(records, key=path_order)),
        outputs=(),
        passed=False,
    )
    # Now, and not after a long run.
    _checked_json(draft)
    return StartedRun(file=file, root=real_root, draft=draft, started_seconds=time.monotonic())


def _checked_json(receipt: Receipt) -> dict[str, object]:
    """The receipt as it is written, once the reader's own rules accept it."""
    written: dict[str, object] = receipt_json(receipt)
    parse_receipt(written)
    return written


def scrub(text: str, places: Sequence[tuple[str, str]]) -> str:
    """Replaces each folder with its stand-in where it is a whole path or the start of one."""
    for folder, stand_in in places:
        pattern: str = re.escape(folder)
        flags: int = 0
        if folder[1:2] == ":":
            # The same path on Windows can be written with either slash and in either case.
            pattern = r"[\\/]".join(re.escape(part) for part in re.split(r"[\\/]", folder))
            flags = re.IGNORECASE
        text = re.sub(rf"{pattern}(?![\w.-])", stand_in, text, flags=flags)
    return text


def _places(root: Path) -> list[tuple[str, str]]:
    """The project before the home folder, because it is usually inside it."""
    home: Path = Path.home()
    folders: dict[str, str] = {str(root): ".", str(home): "~", str(home.resolve()): "~"}
    return [(folder, stand_in) for folder, stand_in in folders.items() if len(folder) > 1]


def _scrub_all(value: object, places: Sequence[tuple[str, str]]) -> object:
    if isinstance(value, str):
        return scrub(value, places)
    if isinstance(value, Mapping):
        return {name: _scrub_all(item, places) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_all(item, places) for item in value]
    return value


def _all_files(paths: Sequence[Path | str]) -> list[Path]:
    files: list[Path] = []
    for path in map(Path, paths):
        if path.is_dir():
            files.extend(sorted(inner for inner in path.rglob("*") if inner.is_file()))
        elif path.is_file():
            files.append(path)
        else:
            raise ReceiptError(f"{path} is not there")
    return files


def _tool_version(name: str, command: Sequence[str]) -> str:
    try:
        said: subprocess.CompletedProcess[str] = subprocess.run(
            list(command),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as error:
        raise ReceiptError(f"tool {name}: could not start {command[0]}: {error.strerror}") from error
    lines: list[str] = [line.strip() for line in said.stdout.splitlines() if line.strip()]
    if said.returncode != 0 or not lines:
        raise ReceiptError(f"tool {name}: {' '.join(command)} gave no version (exit code {said.returncode})")
    return lines[0]


def _write_whole(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=file.parent, prefix=f".{file.name}.", delete=False, encoding="utf-8", newline="\n"
    ) as draft:
        draft.write(text)
    drafted: Path = Path(draft.name)
    # A temporary file is readable by its owner only. A receipt is an ordinary file.
    mask: int = os.umask(0)
    os.umask(mask)
    drafted.chmod(0o666 & ~mask)
    drafted.replace(file)
