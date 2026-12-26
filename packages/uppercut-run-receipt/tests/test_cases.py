"""The cases every language must agree on."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from uppercut_run_receipt import ReceiptError, Source, Verified, parse_receipt, read_source, verify_receipt
from uppercut_run_receipt.receipt import receipt_json, source_json
from uppercut_run_receipt.write import scrub

from .shared_cases import build_repository, cases, load, receipt_with


def name_of(case: dict[str, object]) -> str:
    return str(case["name"])


@pytest.mark.parametrize("case", cases("shape"), ids=name_of)
def test_shape(case: dict[str, object]) -> None:
    receipt: dict[str, object] = receipt_with(case["set"])
    text: str = resources.files("uppercut_run_receipt").joinpath("run-receipt.schema.json").read_text(encoding="utf-8")
    schema: object = json.loads(text)
    assert Draft202012Validator(schema).is_valid(receipt) == (case["error"] is None)
    if case["error"] is None:
        assert receipt_json(parse_receipt(receipt)) == receipt
        return
    with pytest.raises(ReceiptError) as caught:
        parse_receipt(receipt)
    assert str(caught.value).split(":")[0] == case["error"]


@pytest.mark.parametrize("case", cases("source"), ids=name_of)
def test_source(case: dict[str, object], tmp_path: Path) -> None:
    folder: Path = tmp_path / "project"
    build_repository(folder, case["steps"])
    paths: object = case.get("paths", [])
    assert isinstance(paths, list)
    if case["kind"] == "error":
        with pytest.raises(ReceiptError):
            read_source(folder, tuple(paths))
        return
    source: Source = read_source(folder, tuple(paths))
    written: dict[str, object] = source_json(source)
    assert written["kind"] == case["kind"]
    assert written["paths"] == paths
    for name in ("changes", "digest"):
        if name in case:
            assert written[name] == case[name]
    assert str(case.get("reason", "")) in str(written.get("reason", ""))


@pytest.mark.parametrize("case", cases("scrub"), ids=lambda case: str(case["text"]))
def test_scrub(case: dict[str, object]) -> None:
    places: object = load("scrub")["places"]
    assert isinstance(places, list)
    assert scrub(str(case["text"]), [(folder, stand_in) for folder, stand_in in places]) == case["written"]


def test_a_windows_path_is_found_however_it_is_written() -> None:
    places: list[tuple[str, str]] = [("C:\\Users\\kim\\film", "."), ("C:\\Users\\kim", "~")]
    assert scrub("c:/users/Kim/film/out.mp4 C:\\Users\\kim/notes C:\\Users\\kimberly", places) == (
        "./out.mp4 ~/notes C:\\Users\\kimberly"
    )


@pytest.mark.parametrize("case", cases("verify"), ids=name_of)
def test_verify(case: dict[str, object], tmp_path: Path) -> None:
    folder: Path = tmp_path / "evidence"
    folder.mkdir()
    _write_all(folder, case["files"])
    links: object = case.get("links", {})
    assert isinstance(links, dict)
    for name, text in links.items():
        (tmp_path / "elsewhere.txt").write_text(text, encoding="utf-8")
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).symlink_to(tmp_path / "elsewhere.txt")
    if "project" in case:
        (tmp_path / "project").mkdir()
        _write_all(tmp_path / "project", case["project"])
    receipt: Path = folder / "receipt.json"
    receipt.write_text(json.dumps(receipt_with(case.get("set", {}))), encoding="utf-8")
    options: object = case.get("options", {})
    assert isinstance(options, dict)
    verified: Verified = verify_receipt(
        receipt,
        strict=options.get("strict", False),
        require_clean=options.get("requireClean", False),
        commit=options.get("commit"),
        inputs_root=tmp_path / "project" if "project" in case else None,
    )
    assert [[problem.kind, problem.subject] for problem in verified.problems] == case["problems"]


def _write_all(folder: Path, files: object) -> None:
    assert isinstance(files, dict)
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode("utf-8"))
