"""The receipt's shape: what run-receipt.schema.json says, read into named records and written back."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeAlias

SCHEMA: Final[str] = "run-receipt/1"
CHUNK_BYTES: Final[int] = 1 << 20
RUN_NAME: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
STARTED_AT: Final[re.Pattern[str]] = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
COMMIT: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
SHA256: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")
# Relative, with forward slashes, never climbing out: no "/x", "C:x", "a\\b", "a/../b" or empty part.
SAFE_PATH: Final[re.Pattern[str]] = re.compile(r"(?!.*(^|/)\.{0,2}(/|$))[^\\:\0]+", re.DOTALL)

JsonValue: TypeAlias = "None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]"


class ReceiptError(Exception):
    """A receipt cannot be read or written. The message says where and why."""


@dataclass(frozen=True)
class CleanSource:
    """Every file is as committed."""

    commit: str
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class DirtySource:
    """Some files differ from the commit. Two runs with the same commit and digest ran the same files."""

    commit: str
    changes: tuple[str, ...]
    digest: str
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnknownSource:
    """Git could not say. Never the same as clean."""

    reason: str
    paths: tuple[str, ...] = ()


Source: TypeAlias = CleanSource | DirtySource | UnknownSource


@dataclass(frozen=True)
class FileRecord:
    path: str
    sha256: str
    size_bytes: int
    # An input from outside the project. Only its name is kept, because its folder says something about the machine.
    is_outside: bool = False


@dataclass(frozen=True)
class Receipt:
    run: str
    started_at: str
    seconds: float
    command: tuple[str, ...] | None
    source: Source
    system: str
    arch: str
    tools: tuple[tuple[str, str], ...]
    inputs: tuple[FileRecord, ...]
    outputs: tuple[FileRecord, ...]
    passed: bool
    # The run's own numbers and notes, as JSON text so the record stays unchangeable.
    details_json: str | None = None


def parse_receipt(value: object) -> Receipt:
    """Turns decoded JSON into a Receipt, or raises ReceiptError naming the first field that is wrong."""
    top: Mapping[str, object] = _fields(
        value, "receipt", "schema run startedAt seconds command source system tools inputs outputs result".split()
    )
    if top["schema"] != SCHEMA:
        raise ReceiptError(f"schema: must be {SCHEMA}")
    system: Mapping[str, object] = _fields(top["system"], "system", ["os", "arch"])
    tools: object = top["tools"]
    if not isinstance(tools, dict):
        raise ReceiptError("tools: must be an object")
    command: object = top["command"]
    result: Mapping[str, object] = _fields(top["result"], "result", ["passed"], ["details"])
    passed: object = result["passed"]
    if not isinstance(passed, bool):
        raise ReceiptError("result.passed: must be true or false")
    seconds: object = top["seconds"]
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 <= seconds < math.inf:
        raise ReceiptError("seconds: must be a number, 0 or more")
    return Receipt(
        run=_matching(top["run"], "run", RUN_NAME),
        started_at=_matching(top["startedAt"], "startedAt", STARTED_AT),
        seconds=float(seconds),
        command=None if command is None else _command(command),
        source=_parse_source(top["source"]),
        system=_filled(system["os"], "system.os"),
        arch=_filled(system["arch"], "system.arch"),
        tools=tuple((name, _filled(version, f"tools.{name}")) for name, version in tools.items()),
        inputs=_parse_files(top["inputs"], "inputs", may_be_outside=True),
        outputs=_parse_files(top["outputs"], "outputs", may_be_outside=False),
        passed=passed,
        details_json=json_text(result["details"], "result.details") if "details" in result else None,
    )


def receipt_json(receipt: Receipt) -> dict[str, object]:
    """The receipt as it is written, with its fields in a fixed order."""
    result: dict[str, object] = {"passed": receipt.passed}
    if receipt.details_json is not None:
        result["details"] = json.loads(receipt.details_json)
    return {
        "schema": SCHEMA,
        "run": receipt.run,
        "startedAt": receipt.started_at,
        "seconds": receipt.seconds,
        "command": None if receipt.command is None else list(receipt.command),
        "source": source_json(receipt.source),
        "system": {"os": receipt.system, "arch": receipt.arch},
        "tools": dict(receipt.tools),
        "inputs": [_file_json(record) for record in receipt.inputs],
        "outputs": [_file_json(record) for record in receipt.outputs],
        "result": result,
    }


def source_json(source: Source) -> dict[str, object]:
    match source:
        case CleanSource(commit=commit, paths=paths):
            return {"kind": "clean", "commit": commit, "paths": list(paths)}
        case DirtySource(commit=commit, changes=changes, digest=digest, paths=paths):
            return {
                "kind": "dirty",
                "commit": commit,
                "paths": list(paths),
                "changes": list(changes),
                "digest": digest,
            }
        case UnknownSource(reason=reason, paths=paths):
            return {"kind": "unknown", "paths": list(paths), "reason": reason}
    raise AssertionError(f"unexpected {source!r}")


def json_text(value: object, where: str) -> str:
    """The value as JSON text, or a ReceiptError for one JSON has no way to write, such as NaN."""
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ReceiptError(f"{where}: {error}") from error


def hash_file(path: Path) -> tuple[str, int]:
    """The SHA-256 and size of a file, or a ReceiptError when it cannot be read."""
    try:
        with path.open("rb") as stream:
            digest: hashlib._Hash = hashlib.sha256()
            while chunk := stream.read(CHUNK_BYTES):
                digest.update(chunk)
            return digest.hexdigest(), stream.tell()
    except OSError as error:
        raise ReceiptError(f"cannot read {path}: {error.strerror}") from error


def path_order(path: str) -> bytes:
    """Paths sort by their UTF-8 bytes, as Git sorts them, so every language agrees."""
    return path.encode("utf-8", errors="surrogateescape")


def _parse_source(value: object) -> Source:
    kind: object = value.get("kind") if isinstance(value, dict) else None
    if kind == "clean":
        clean: Mapping[str, object] = _fields(value, "source", ["kind", "commit", "paths"])
        return CleanSource(_matching(clean["commit"], "source.commit", COMMIT), _paths(clean["paths"], "source.paths"))
    if kind == "dirty":
        dirty: Mapping[str, object] = _fields(value, "source", ["kind", "commit", "paths", "changes", "digest"])
        # Names as Git gives them. Nothing opens them, so they may hold a colon or a backslash.
        changes: tuple[str, ...] = _texts(dirty["changes"], "source.changes")
        if not changes:
            raise ReceiptError("source.changes: a dirty tree has at least one")
        return DirtySource(
            commit=_matching(dirty["commit"], "source.commit", COMMIT),
            changes=changes,
            digest=_matching(dirty["digest"], "source.digest", SHA256),
            paths=_paths(dirty["paths"], "source.paths"),
        )
    if kind == "unknown":
        unknown: Mapping[str, object] = _fields(value, "source", ["kind", "paths", "reason"])
        return UnknownSource(_filled(unknown["reason"], "source.reason"), _paths(unknown["paths"], "source.paths"))
    raise ReceiptError("source.kind: must be clean, dirty or unknown")


def _parse_files(value: object, where: str, *, may_be_outside: bool) -> tuple[FileRecord, ...]:
    if not isinstance(value, list):
        raise ReceiptError(f"{where}: must be a list")
    records: list[FileRecord] = []
    for index, item in enumerate(value):
        here: str = f"{where}[{index}]"
        entry: Mapping[str, object] = _fields(
            item, here, ["path", "sha256", "bytes"], ["outside"] if may_be_outside else []
        )
        size: object = entry["bytes"]
        if isinstance(size, float) and size.is_integer():
            size = int(size)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ReceiptError(f"{here}.bytes: must be a whole number, 0 or more")
        if entry.get("outside", True) is not True:
            raise ReceiptError(f"{here}.outside: must be true, or left out")
        path: str = _matching(entry["path"], f"{here}.path", SAFE_PATH)
        records.append(FileRecord(path, _matching(entry["sha256"], f"{here}.sha256", SHA256), size, "outside" in entry))
    if len({record.path for record in records}) < len(records):
        raise ReceiptError(f"{where}: a path is listed twice")
    return tuple(records)


def _file_json(record: FileRecord) -> dict[str, object]:
    written: dict[str, object] = {"path": record.path, "sha256": record.sha256, "bytes": record.size_bytes}
    return {**written, "outside": True} if record.is_outside else written


def _fields(value: object, where: str, required: list[str], optional: list[str] | None = None) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ReceiptError(f"{where}: must be an object")
    prefix: str = "" if where == "receipt" else f"{where}."
    for name in required:
        if name not in value:
            raise ReceiptError(f"{prefix}{name}: is missing")
    for name in value:
        if name not in required and name not in (optional or []):
            raise ReceiptError(f"{prefix}{name}: is not a known field")
    return value


def _matching(value: object, where: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ReceiptError(f"{where}: is not in the expected form")
    return value


def _filled(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReceiptError(f"{where}: must be a text that is not empty")
    return value


def _command(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(word, str) for word in value):
        raise ReceiptError("command: must be null or a list of texts")
    return tuple(value)


def _paths(value: object, where: str) -> tuple[str, ...]:
    return tuple(_matching(path, f"{where}[{index}]", SAFE_PATH) for index, path in enumerate(_texts(value, where)))


def _texts(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ReceiptError(f"{where}: must be a list")
    texts: tuple[str, ...] = tuple(_filled(text, f"{where}[{index}]") for index, text in enumerate(value))
    if len(set(texts)) < len(texts):
        raise ReceiptError(f"{where}: a path is listed twice")
    return texts
