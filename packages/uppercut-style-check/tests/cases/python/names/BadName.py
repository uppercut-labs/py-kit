# expect: PY030
import ctypes
import unittest
from os import *  # expect: PY030
from typing import TypeAlias

import flask

app: flask.Flask = flask.Flask("app")
json_value: TypeAlias = "str | int"  # expect: PY030


class HTTPServer:
    limit: int = 3


class video_mode:  # expect: PY030
    limit: int = 3


class StoreImpl:  # expect: PY030
    def __init__(self) -> None:
        self.__rows: int = 0  # expect: PY030
        self._names: int = 0

    def __reset(self) -> None:  # expect: PY030
        self.__rows = 0

    def __len__(self) -> int:
        return self.__rows


class IStore:  # expect: PY030
    size: int = 0


class POINT_t(ctypes.Structure):
    pass


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.size: int = 0


def loadRows(rowCount: int) -> int:  # expect: PY030
    lastRow: int = rowCount - 1  # expect: PY030
    MAX: int = 4
    X: int = lastRow
    return X + MAX


@app.get("/users")
def user(userId: str) -> str:
    return userId


def silenced() -> None:
    from os import path  # noqa  # expect: PY033

    path.exists("a")  # type: ignore  # expect: PY033
    path.exists("a")  # type: ignore[arg-type]  # expect: PY033
    path.exists("a")  # type: ignore[arg-type]  # the stub is too narrow
    path.exists("a")  # noqa: PTH110 the caller passes a string
    # The stub is too narrow.
    path.exists("a")  # type: ignore[arg-type]
    print("""
	a tab in a text is content
""")
    if path.exists("b"):
	    print("tab")  # expect: PY033
