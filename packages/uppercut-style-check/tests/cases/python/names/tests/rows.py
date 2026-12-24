# ruff: noqa  # expect: PY033
import json


def test_reads() -> None:
    rows: list[int] = json.loads("[1]")
    assert rows == [1]
