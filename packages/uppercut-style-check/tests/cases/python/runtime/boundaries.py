import contextlib
import csv
import json
import os
import pickle
import subprocess
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO


def files(path: str) -> list[object]:
    rows: list[object] = list(csv.reader(open(path, encoding="utf-8")))  # expect: PY025
    raw: object = json.load(open(path, encoding="utf-8"))  # expect: PY025
    handle: TextIO = open(path, encoding="utf-8")  # expect: PY025
    rows.append(handle.read())
    handle.close()
    with open(path, encoding="utf-8") as text, contextlib.closing(open(path, encoding="utf-8")) as other:
        rows.extend([text.read(), other.read(), raw])
    return rows


def guarded(path: str) -> str:
    handle: TextIO = open(path, encoding="utf-8")
    try:
        return handle.read()
    finally:
        handle.close()


def opened(path: str) -> TextIO:
    return open(path, encoding="utf-8")


class Log:
    def __init__(self, path: str) -> None:
        self.handle: TextIO = open(path, "a", encoding="utf-8")

    def __del__(self) -> None:  # expect: PY025
        self.handle.flush()


class SafeLog:
    def __init__(self, path: str) -> None:
        self.handle: TextIO = open(path, "a", encoding="utf-8")

    def close(self) -> None:
        self.handle.close()

    def __del__(self) -> None:
        self.close()


def clocks(path: Path) -> list[object]:
    started: float = time.time()
    steady: float = time.monotonic()
    return [
        datetime.utcnow(),  # expect: PY026
        datetime.now(),  # expect: PY026
        datetime.fromtimestamp(3),  # expect: PY026
        datetime.now(timezone.utc),
        datetime.now(tz=timezone.utc),
        datetime.now().astimezone(),
        datetime.fromtimestamp(3, timezone.utc),
        time.time() - started,  # expect: PY026
        time.time() - path.stat().st_mtime,
        time.time() - 3600,
        time.monotonic() - steady,
    ]


def comprehensions(names: list[str]) -> list[str]:
    [print(name) for name in names]  # expect: PY027
    return [name.upper() for name in names]


def paths(folder: str) -> list[object]:
    return [
        os.path.join(folder, "a.txt"),  # expect: PY028
        os.path.exists(folder),
        Path(folder) / "a.txt",
    ]


def commands(name: str, log: Path) -> Iterator[object]:
    os.system(name)  # expect: PY028
    subprocess.run(name, shell=True, check=True)  # expect: PY028
    subprocess.run("ls | wc -l", shell=True, check=True)  # review: PY028
    subprocess.run([name])  # expect: PY028
    yield subprocess.run([name], capture_output=True).stdout  # expect: PY028
    subprocess.run([name], check=False)
    done: subprocess.CompletedProcess[bytes] = subprocess.run([name])
    if done.returncode != 0:
        yield done.stderr
    lost: subprocess.CompletedProcess[bytes] = subprocess.run([name])  # expect: PY028
    yield lost.stdout
    with log.open("wb") as raw, open(log, "w") as output:
        subprocess.run([name], stdout=output, stderr=raw, check=True)


def texts(path: Path) -> list[object]:
    path.write_text("a")  # expect: PY028
    path.write_text("a", encoding="utf-8")
    path.write_text("a", "utf-8")
    with open(path) as text, open(path, "rb") as raw, open(path, "w") as other:  # expect: PY028
        other.write("a")
        return [
            text.read(),
            raw.read(),
            path.read_text(),  # expect: PY028
            path.read_text(encoding="utf-8"),
            pickle.loads(raw.read()),  # review: PY029
        ]
