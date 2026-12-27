"""What the pool keeps on disk: a lock for each simulator, and a note of what has to be put back.

The lock is the system's own (`flock`). It is free the moment no process holds it, so nothing has to guess whether a
lock is stale. The note is written before each change. When a job dies, the note is what the next one puts right.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

HOME_VARIABLE: Final[str] = "SIMULATOR_POOL_HOME"


@dataclass
class Note:
    """The note of one simulator. `undo` holds simctl calls, the latest change first."""

    name: str
    udid: str | None = None
    made: bool = False
    """Whether the pool made this simulator. One that it did not make is never turned off, emptied or deleted."""
    throwaway: bool = False
    holder: str | None = None
    since: str | None = None
    undo: list[list[str]] = field(default_factory=list)


def state_folder(environment: Mapping[str, str] = os.environ) -> Path:
    """Where locks and notes are."""
    given: str | None = environment.get(HOME_VARIABLE)
    return Path(given) if given else Path.home() / ".local/state/simulator-pool"


class Slot:
    """One simulator of the pool, by name. Only the process that holds its lock may change its note."""

    def __init__(self, folder: Path, name: str) -> None:
        """Opens nothing yet."""
        readable: str = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:40]
        self.key: Final[str] = f"{readable}.{hashlib.sha256(name.encode()).hexdigest()[:8]}"
        self.name: Final[str] = name
        self._folder: Final[Path] = folder
        self._note: Final[Path] = folder / f"{self.key}.json"
        self._lock: Final[Path] = folder / f"{self.key}.lock"
        self._handle: int | None = None

    @property
    def handle(self) -> int:
        """The open lock file. A process that inherits it keeps the lock."""
        if self._handle is None:
            raise RuntimeError(f"{self.name} is not locked")
        return self._handle

    def try_lock(self) -> bool:
        """Takes the lock when it is free. Never waits."""
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        while True:
            handle: int = os.open(self._lock, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                os.close(handle)
                if error.errno in (errno.EWOULDBLOCK, errno.EACCES):
                    return False
                raise
            if self._is_current(handle):
                self._handle = handle
                return True
            os.close(handle)

    def unlock(self) -> None:
        """Gives the lock back, also when a process that inherited it is still there."""
        if self._handle is not None:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
            os.close(self._handle)
            self._handle = None

    def is_held(self) -> bool:
        """Whether some process holds the lock right now."""
        try:
            handle: int = os.open(self._lock, os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        finally:
            os.close(handle)
        return False

    def read(self) -> Note:
        """The note, or a fresh one. A note that cannot be read is treated as none."""
        return _read_note(self._note) or Note(self.name)

    def write(self, note: Note) -> None:
        """Keeps the note. It is replaced whole, so a crash never leaves half of one."""
        part: Path = self._note.with_suffix(".part")
        part.write_text(json.dumps(asdict(note), indent=2) + "\n", encoding="utf-8")
        part.replace(self._note)

    def forget(self) -> None:
        """Removes the files of a throwaway simulator. Call it with the lock held."""
        self._note.unlink(missing_ok=True)
        self._lock.unlink(missing_ok=True)

    def _is_current(self, handle: int) -> bool:
        """Whether the locked file is still the one on disk, and not one that `forget` removed in between."""
        try:
            return os.path.samestat(os.fstat(handle), os.stat(self._lock))
        except FileNotFoundError:
            return False


def all_slots(folder: Path) -> Iterator[Slot]:
    """Every simulator the pool has a note of, by name."""
    notes: list[Note | None] = [_read_note(file) for file in sorted(folder.glob("*.json"))]
    for note in notes:
        if note is not None:
            yield Slot(folder, note.name)


def _read_note(file: Path) -> Note | None:
    try:
        value: object = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        return None
    udid, holder, since, undo = (value.get(key) for key in ("udid", "holder", "since", "undo"))
    calls: list[list[str]] = [[str(word) for word in call] for call in undo if isinstance(call, list)] if isinstance(undo, list) else []
    return Note(
        name=value["name"],
        udid=udid if isinstance(udid, str) else None,
        made=value.get("made") is True,
        throwaway=value.get("throwaway") is True,
        holder=holder if isinstance(holder, str) else None,
        since=since if isinstance(since, str) else None,
        undo=calls,
    )
