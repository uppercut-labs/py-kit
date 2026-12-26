"""Reading a receipt back and finding out whether it is still true."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias

from uppercut_run_receipt.receipt import (
    CleanSource,
    DirtySource,
    FileRecord,
    Receipt,
    ReceiptError,
    UnknownSource,
    hash_file,
    parse_receipt,
    path_order,
)

ProblemKind: TypeAlias = Literal["missing", "changed", "escapes", "unlisted", "failed", "not-clean", "other-commit"]


@dataclass(frozen=True)
class Problem:
    kind: ProblemKind
    # The file it is about, or for the last three kinds a word on what was found.
    subject: str


@dataclass(frozen=True)
class Verified:
    receipt: Receipt
    problems: tuple[Problem, ...]
    # Inputs that were not looked at: all of them without inputs_root, and always the ones from outside the project.
    unchecked_inputs: tuple[str, ...]


def verify_receipt(
    file: Path,
    *,
    strict: bool = False,
    require_clean: bool = False,
    commit: str | None = None,
    inputs_root: Path | None = None,
) -> Verified:
    """Hashes every output again and reports what no longer fits. Raises ReceiptError when file is no receipt.

    strict also reports files in the receipt's folder that it does not list. require_clean refuses a dirty or
    unknown source. commit is the full id the run must have used. inputs_root is the project to hash inputs in.
    """
    try:
        value: object = json.loads(file.read_text(encoding="utf-8"))
    except OSError as error:
        raise ReceiptError(f"cannot read {file}: {error.strerror}") from error
    except ValueError as error:
        raise ReceiptError(f"{file} is not JSON: {error}") from error
    receipt: Receipt = parse_receipt(value)
    folder: Path = file.parent.resolve()
    problems: list[Problem] = _file_problems(receipt.outputs, folder)
    unchecked: list[str] = []
    for record in receipt.inputs:
        if inputs_root is None or record.is_outside:
            unchecked.append(record.path)
        else:
            problems.extend(_file_problems((record,), inputs_root.resolve()))
    if strict:
        listed: set[str] = {record.path for record in receipt.outputs} | {file.name}
        found: list[str] = [path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()]
        problems.extend(Problem("unlisted", name) for name in sorted(set(found) - listed, key=path_order))
    if not receipt.passed:
        problems.append(Problem("failed", receipt.run))
    if require_clean and not isinstance(receipt.source, CleanSource):
        problems.append(Problem("not-clean", describe_source(receipt)))
    if commit is not None and (isinstance(receipt.source, UnknownSource) or receipt.source.commit != commit):
        problems.append(Problem("other-commit", describe_source(receipt)))
    return Verified(receipt, tuple(problems), tuple(unchecked))


def describe_source(receipt: Receipt) -> str:
    """The code the run used, in a few words that never let a changed tree pass for its commit."""
    match receipt.source:
        case CleanSource(commit=commit):
            return f"commit {commit[:12]}"
        case DirtySource(commit=commit, changes=changes):
            more: str = f" and {len(changes) - 1} more" if len(changes) > 1 else ""
            return f"commit {commit[:12]} with changes to {changes[0]}{more}"
        case UnknownSource(reason=reason):
            return f"unknown source, {reason}"
    raise AssertionError(f"unexpected {receipt.source!r}")


def _file_problems(records: tuple[FileRecord, ...], folder: Path) -> list[Problem]:
    problems: list[Problem] = []
    for record in records:
        path: Path = folder / record.path
        if not path.is_file():
            problems.append(Problem("missing", record.path))
        elif not path.resolve().is_relative_to(folder):
            problems.append(Problem("escapes", record.path))
        elif hash_file(path) != (record.sha256, record.size_bytes):
            problems.append(Problem("changed", record.path))
    return problems
