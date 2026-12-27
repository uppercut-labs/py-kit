"""The shared cases, which the TypeScript package runs too."""

import dataclasses
import json
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import Final, NoReturn, TypeAlias

import pytest
from uppercut_app_update_manifest import (
    MAX_MANIFEST_BYTES,
    AlreadyCurrent,
    CannotCompare,
    Decision,
    Installed,
    NoFile,
    NoUpdate,
    Offer,
    RefusedManifest,
    SystemTooOld,
    Update,
    UpdateFile,
    compare_systems,
    compare_versions,
    decide_update,
    is_check_due,
    is_intact,
    is_version,
    read_update,
)

Json: TypeAlias = dict[str, object]
_CASES: Final[Path] = Path(__file__).parent / "cases"


def _load(name: str) -> Json:
    value: Json = json.loads((_CASES / f"{name}.json").read_text(encoding="utf-8"))
    return value


def _cases(name: str) -> list[Json]:
    cases: object = _load(name)["cases"]
    assert isinstance(cases, list)
    assert cases
    return cases


def assert_never(value: NoReturn) -> NoReturn:
    # typing has its own from Python 3.11.
    raise AssertionError(f"not handled: {value!r}")


def _name(case: Json) -> str:
    return str(case["name"])


def _strings(value: object) -> list[str]:
    assert isinstance(value, list)
    assert value
    return [str(item) for item in value]


def _pairs(value: object) -> list[tuple[str, str]]:
    assert isinstance(value, list)
    return [(str(left), str(right)) for left, right in value]


def _plain(value: Update | UpdateFile) -> Json:
    """The fields that are there, in the names of the cases."""
    fields: Json = {name: item for name, item in vars(value).items() if item is not None}
    if isinstance(value, Update):
        fields["files"] = [_plain(file) for file in value.files]
    return fields


def _update(fields: Mapping[str, object]) -> Update:
    files: object = fields["files"]
    assert isinstance(files, list)
    whole: Json = {**fields, "files": [UpdateFile(**file) for file in files]}
    return dataclasses.replace(Update(shape="app-update", version="", files=()), **whole)  # type: ignore[arg-type]  # the cases hold the right types


@pytest.mark.parametrize("case", _cases("manifests"), ids=_name)
def test_reads_every_manifest_as_its_case_says(case: Json) -> None:
    text: object = case["text"] if "text" in case else json.dumps(case["manifest"])
    allow: object = case.get("allow")
    most: object = case.get("max_file_bytes", 4 * 1024**3)
    assert isinstance(text, str)
    assert isinstance(most, int)
    read: Update | NoUpdate | RefusedManifest = read_update(
        text,
        app=str(case["app"]),
        manifest_url=str(case["manifest_url"]),
        allow=None if allow is None else _strings(allow),
        max_file_bytes=most,
    )
    answer: Json
    match read:
        case Update():
            answer = {"kind": "update", "update": _plain(read)}
        case NoUpdate():
            answer = {"kind": "none"}
        case RefusedManifest(rule=rule, where=where):
            answer = {"kind": "refused", "rule": rule, "where": where}
        case unexpected:
            assert_never(unexpected)
    assert answer == case["expect"]


def test_refuses_a_manifest_past_the_limit_counted_in_bytes() -> None:
    text: str = json.dumps({"version": "1.0.0", "notes": "é" * (MAX_MANIFEST_BYTES // 2)}, ensure_ascii=False)
    assert len(text) < MAX_MANIFEST_BYTES
    read: object = read_update(text, app="a", manifest_url="https://example.com/u.json")
    assert isinstance(read, RefusedManifest)
    assert read.rule == "too-large"


def test_lists_inside_lists_do_not_bring_it_down() -> None:
    text: str = '{"version":"1.0.0","x":' + "[" * 100_000 + "]" * 100_000 + "}"
    assert isinstance(read_update(text, app="a", manifest_url="https://example.com/u"), RefusedManifest)


def test_raises_when_the_apps_own_arguments_are_wrong() -> None:
    with pytest.raises(ValueError, match="https"):
        read_update("{}", app="a", manifest_url="http://example.com/u.json")
    with pytest.raises(ValueError, match="ends in /"):
        read_update("{}", app="a", manifest_url="https://example.com/u", allow=["https://example.com"])


def test_puts_versions_and_systems_in_order() -> None:
    cases: Json = _load("versions")
    order: list[str] = _strings(cases["oldest_first"])
    for index, left in enumerate(order):
        for other, right in enumerate(order):
            expected: int = (index > other) - (index < other)
            assert (left, right, compare_versions(left, right)) == (left, right, expected)
    systems: list[str] = _strings(cases["systems_oldest_first"])
    for index, left in enumerate(systems):
        for other, right in enumerate(systems):
            assert compare_systems(left, right) == (index > other) - (index < other)
    assert [compare_versions(*pair) for pair in _pairs(cases["equal"])] == [0, 0, 0]
    assert [compare_systems(*pair) for pair in _pairs(cases["systems_equal"])] == [0] * 8


def test_refuses_what_is_not_a_version() -> None:
    assert [text for text in _strings(_load("versions")["not_versions"]) if is_version(text)] == []
    with pytest.raises(ValueError, match="not a version"):
        compare_versions("1.0.0", "1.0")


@pytest.mark.parametrize("case", _cases("decisions"), ids=_name)
def test_decides_as_every_case_says(case: Json) -> None:
    update: object = case["update"]
    installed: object = case["installed"]
    assert isinstance(update, dict)
    assert isinstance(installed, dict)
    decision: Decision = decide_update(_update(update), Installed(**installed))
    answer: Json
    match decision:
        case Offer(version=version, file=file):
            answer = {"kind": "offer", "version": version}
            if file is not None:
                answer["file"] = _plain(file)
        case SystemTooOld(min_system=min_system):
            answer = {"kind": "system-too-old", "min_system": min_system}
        case AlreadyCurrent():
            answer = {"kind": "current"}
        case NoFile():
            answer = {"kind": "no-file"}
        case CannotCompare():
            answer = {"kind": "cannot-compare"}
        case unexpected:
            assert_never(unexpected)
    assert answer == case["expect"]


def test_asks_again_after_the_interval_the_first_time_and_when_the_clock_went_back() -> None:
    day: int = 86_400_000
    assert is_check_due(None, 5, day)
    assert not is_check_due(1000, 1000 + day - 1, day)
    assert is_check_due(1000, 1000 + day, day)
    assert is_check_due(1000, 999, day)


def test_tells_a_whole_download_from_a_broken_one(tmp_path: Path) -> None:
    path: Path = tmp_path / "radio.apk"
    path.write_bytes(b"the whole file")
    file: UpdateFile = UpdateFile("android", "radio.apk", 14, sha256(b"the whole file").hexdigest())
    assert is_intact(path, file)
    path.write_bytes(b"the whole fil")
    assert not is_intact(path, file)
    path.write_bytes(b"the whole filE")
    assert not is_intact(path, file)
