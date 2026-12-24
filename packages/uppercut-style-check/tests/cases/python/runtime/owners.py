import asyncio
import os
import subprocess
import time
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Protocol

import requests


class TextTools:  # expect: PY015
    @staticmethod
    def trim(text: str) -> str:
        return text.strip()


class NullSink:  # review: PY015
    def write(self, text: str) -> None:
        print(text)


class Sink(Protocol):
    def write(self, text: str) -> None: ...


class CacheManager:  # review: PY015
    def __init__(self) -> None:
        self._items: dict[str, int] = {}
        self._names: list[str] = []
        self._total: int = 0
        self.token: str = os.environ["TOKEN"]  # expect: PY020
        self.region: str = os.getenv("REGION", "us")  # expect: PY020
        self.child: Mapping[str, str] = {**os.environ, "MODE": "child"}

    @property
    def items(self) -> dict[str, int]:
        return self._items  # expect: PY019

    @property
    def view(self) -> Mapping[str, int]:
        return self._items

    def names(self) -> tuple[str, ...]:
        return tuple(self._names)

    def total(self) -> int:
        return self._total

    def _own(self) -> list[str]:
        return self._names


@dataclass(frozen=True)
class Reply:
    text: str


class AppSettings:
    def __init__(self) -> None:
        self.token: str = os.environ["TOKEN"]


async def nested(name: str) -> Awaitable[Reply]:  # expect: PY022
    return asyncio.sleep(0, Reply(name))


def starts(name: str) -> Awaitable[Reply]:
    return asyncio.sleep(0, Reply(name))


async def blocks(url: str) -> Reply:
    time.sleep(1)  # expect: PY022
    text: str = requests.get(url, timeout=5).text  # expect: PY022
    done: subprocess.CompletedProcess[bytes] = await asyncio.to_thread(subprocess.run, ["true"], check=True)
    await asyncio.to_thread(time.sleep, 1)
    return Reply(text + str(done.returncode))


async def tasks(name: str) -> None:
    asyncio.create_task(blocks(name))  # expect: PY023
    asyncio.get_running_loop().create_task(blocks(name))  # expect: PY023
    kept: asyncio.Task[Reply] = asyncio.create_task(blocks(name))
    async with asyncio.TaskGroup() as group:
        group.create_task(blocks(name))
    await kept


def main() -> int:
    subprocess.run(["true"], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
