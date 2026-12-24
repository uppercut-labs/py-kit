import asyncio
import contextlib
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeAlias, TypeGuard, assert_never


@dataclass(frozen=True)
class Saved:
    record: str


@dataclass(frozen=True)
class Rejected:
    reason: str


Result: TypeAlias = Saved | Rejected


def complete(result: Result) -> str:
    match result:
        case Saved(record=record):
            return record
        case Rejected(reason=reason):
            return reason
    assert_never(result)


def complete_inside(result: Result) -> str:
    match result:
        case Saved(record=record):
            return record
        case Rejected(reason=reason):
            return reason
        case _ as unreachable:
            assert_never(unreachable)


def incomplete(result: Result) -> str:
    label: str = ""
    match result:  # expect: PY008
        case Saved():
            label = "saved"
        case Rejected():
            label = "rejected"
    return label


def silent(result: Result) -> str:
    match result:
        case Saved():
            return "saved"
        case Rejected():
            return "rejected"
        case _:  # review: PY008
            return "other"


def plain_values(value: object) -> str:
    match value:
        case str() | int():
            return "scalar"
        case Saved():
            return "saved"
    return "other"


class LoadError(Exception):
    """A file that could not be read."""


def swallow(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except Exception:  # expect: PY013
        return []


def swallow_quietly(path: str) -> None:
    try:
        os.remove(path)
    except (ValueError, Exception):  # expect: PY013
        pass
    with contextlib.suppress(Exception):  # expect: PY013
        os.remove(path)
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def report(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except FileNotFoundError:
        return []
    except Exception as error:
        print(error)
        return []


def is_online(host: str) -> bool:
    try:
        return os.system(host) == 0  # expect: PY028
    except Exception:  # review: PY013
        return False


def translate(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except FileNotFoundError:
        raise LoadError(path)  # expect: PY013
    except PermissionError as error:
        raise LoadError(path) from error
    except NotADirectoryError as error:
        print(error)
        raise
    except OSError as error:
        raise SystemExit(f"cannot read {path}: {error}")


def is_ready(name: str) -> str:  # expect: PY013
    return name


def is_text(value: object) -> TypeGuard[str]:
    return isinstance(value, str)


def parse_port(text: str) -> int | None:  # expect: PY013
    return int(text) if text.isdigit() else None


def parse_name(text: str) -> str:
    assert text, "a name"  # review: PY014
    return text


def find_name(text: str) -> str | None:
    return text or None


async def wait(task: "asyncio.Task[None]") -> None:
    try:
        await task
    except asyncio.CancelledError:  # expect: PY024
        print("stopped")


async def stop(task: "asyncio.Task[None]") -> None:
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def everything(path: str) -> None:
    try:
        os.remove(path)
    except:  # expect: PY024
        print("failed")
    try:
        os.remove(path)
    except BaseException:  # expect: PY024
        print("failed")
    try:
        os.remove(path)
    except BaseException:
        print("failed")
        raise
    try:
        os.remove(path)
    except KeyboardInterrupt:
        sys.exit(1)


def carry(path: str, failures: list[BaseException]) -> None:
    try:
        os.remove(path)
    except BaseException as error:  # review: PY024
        failures.append(error)


def notify(callback: "Callable[[str], None]") -> None:
    try:
        callback("done")
    except Exception:  # review: PY013
        pass  # A broken listener must not stop the download.
    try:
        callback("again")
    except Exception:  # noqa: BLE001  # expect: PY013, PY033
        pass
