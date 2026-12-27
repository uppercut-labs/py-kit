from __future__ import annotations

import base64
import json
import traceback
from pathlib import Path
from typing import Final, TypedDict, cast

import pytest

from uppercut_env_file import EnvFileError, ParsedEnv, find_env_file, key_names, parse_env, require_key, require_keys

CASES: Final[Path] = Path(__file__).parent / "cases" / "cases.json"


class Case(TypedDict, total=False):
    name: str
    text: str
    base64: str
    keys: list[str]
    environment: dict[str, str]
    values: dict[str, str]
    names: list[str]
    error: str


def shared(group: str) -> list[Case]:
    # The case file is this package's own, and every field a test needs is compared below.
    cases: list[Case] = cast("dict[str, list[Case]]", json.loads(CASES.read_text(encoding="utf-8")))[group]
    assert len(cases) > 3
    return cases


def case_name(case: Case) -> str:
    return case["name"]


def write_case(case: Case) -> None:
    if "text" in case:
        Path("keys.env").write_bytes(case["text"].encode("utf-8"))
    elif "base64" in case:
        Path("keys.env").write_bytes(base64.b64decode(case["base64"]))


@pytest.fixture(autouse=True)
def in_empty_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


def check_lookup(case: Case, token: bool) -> None:
    write_case(case)
    if "error" in case:
        with pytest.raises(EnvFileError) as caught:
            require_keys(case["keys"], "keys.env", environment=case.get("environment", {}), token=token)
        assert str(caught.value) == case["error"]
    else:
        found: dict[str, str] = require_keys(
            case["keys"], "keys.env", environment=case.get("environment", {}), token=token
        )
        assert found == case["values"]


@pytest.mark.parametrize("case", shared("lookups"), ids=case_name)
def test_lookup(case: Case) -> None:
    check_lookup(case, token=False)


@pytest.mark.parametrize("case", shared("tokens"), ids=case_name)
def test_token_lookup(case: Case) -> None:
    check_lookup(case, token=True)


@pytest.mark.parametrize("case", shared("names"), ids=case_name)
def test_names(case: Case) -> None:
    write_case(case)
    if "error" in case:
        with pytest.raises(EnvFileError) as caught:
            key_names("keys.env")
        assert str(caught.value) == case["error"]
    else:
        assert list(key_names("keys.env")) == case["names"]


def test_one_key_looks_at_the_process_environment_first(monkeypatch: pytest.MonkeyPatch) -> None:
    Path("keys.env").write_text("ENV_FILE_TEST_KEY=file\n", encoding="utf-8")
    assert require_key("ENV_FILE_TEST_KEY", "keys.env") == "file"
    monkeypatch.setenv("ENV_FILE_TEST_KEY", "environment")
    assert require_key("ENV_FILE_TEST_KEY", "keys.env") == "environment"
    assert require_key("ENV_FILE_TEST_KEY", "keys.env", environment={}) == "file"


def test_a_folder_cannot_be_read() -> None:
    Path("keys.env").mkdir()
    with pytest.raises(EnvFileError, match=r"^keys\.env cannot be read$"):
        require_key("A", "keys.env", environment={})


@pytest.mark.parametrize("data", [b'A="hunter2"x\n', b"A=hunter2 x\n", b"A=hunter2\xff\n"])
def test_the_value_stays_out_of_the_whole_traceback(data: bytes) -> None:
    Path("keys.env").write_bytes(data)
    with pytest.raises(EnvFileError) as caught:
        require_key("A", "keys.env", environment={}, token=True)
    assert "hunter2" not in "".join(traceback.format_exception(None, caught.value, caught.value.__traceback__))
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def test_parsed_text_reports_problems_and_hides_values_from_repr() -> None:
    env: ParsedEnv = parse_env('A=1\nB="x\nA=hunter2\nC=\n')
    assert env.values == {"A": "hunter2", "C": ""}
    assert env.malformed == ("B",)
    assert env.repeated == ("A",)
    assert "hunter2" not in repr(env)


def test_find_takes_the_nearest_file_at_or_above_the_start(tmp_path: Path) -> None:
    start: Path = tmp_path / "work" / "repo" / "scripts"
    start.mkdir(parents=True)
    (tmp_path / "work" / "shared.env").touch()
    assert find_env_file("shared.env", start=start) == tmp_path / "work" / "shared.env"
    (tmp_path / "work" / "repo" / "shared.env").touch()
    assert find_env_file("shared.env", start=start) == tmp_path / "work" / "repo" / "shared.env"


def test_find_passes_over_a_folder_of_that_name(tmp_path: Path) -> None:
    (tmp_path / "work" / ".env").mkdir(parents=True)
    (tmp_path / ".env").touch()
    assert find_env_file(".env", start=tmp_path / "work") == tmp_path / ".env"


def test_find_puts_the_override_first_and_the_places_last(tmp_path: Path) -> None:
    place: Path = tmp_path / "shared.env"
    place.touch()
    gone: dict[str, str] = {"SHARED_ENV": "/gone/shared.env"}
    assert find_env_file("shared.env", override="SHARED_ENV", environment=gone) == Path("/gone/shared.env")
    assert find_env_file("shared.env", override="SHARED_ENV", environment={"SHARED_ENV": " "}) == place
    assert find_env_file("shared.env", start="/", places=["/gone/shared.env", place]) == place
    with pytest.raises(EnvFileError, match=r"^shared\.env was not found; set SHARED_ENV to its path$"):
        find_env_file("shared.env", start="/", override="SHARED_ENV", environment={})
