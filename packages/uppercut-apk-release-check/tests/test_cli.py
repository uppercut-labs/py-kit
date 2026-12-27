"""The command, run as a program."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .apk_builder import PACKAGE, App, build, identity


def run(*arguments: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "uppercut_apk_release_check", *map(str, arguments)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )


@pytest.fixture
def apk(tmp_path: Path) -> Path:
    path: Path = tmp_path / "app-release.apk"
    path.write_bytes(build())
    return path


@pytest.fixture
def pins(tmp_path: Path) -> Path:
    path: Path = tmp_path / "apk.json"
    digest: str = identity().sha256.upper()
    colons: str = ":".join(digest[start : start + 2] for start in range(0, 64, 2))
    content: dict[str, object] = {
        "package": PACKAGE,
        "certificates": [colons],
        "permissions": ["android.permission.INTERNET"],
        "min_sdk": 26,
    }
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def test_a_pass_writes_the_record(apk: Path, pins: Path, tmp_path: Path) -> None:
    record: Path = tmp_path / "release.json"
    done: subprocess.CompletedProcess[str] = run(
        "check", apk, "--expect", pins, "--newer-than", "11", "--record", record
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "FAIL" not in done.stdout
    written: dict[str, object] = json.loads(record.read_text(encoding="utf-8"))
    assert written["version_code"] == 12
    assert written["bytes"] == apk.stat().st_size
    assert f"sha256 {written['sha256']}" in done.stdout
    shown: subprocess.CompletedProcess[str] = run("show", apk)
    assert (shown.returncode, json.loads(shown.stdout)) == (0, written)


def test_a_failure_says_so_and_takes_the_old_record_away(
    apk: Path, pins: Path, tmp_path: Path
) -> None:
    record: Path = tmp_path / "release.json"
    record.write_text("{}", encoding="utf-8")
    done: subprocess.CompletedProcess[str] = run(
        "check", apk, "--expect", pins, "--newer-than", "12", "--record", record
    )
    assert done.returncode == 1
    assert "FAIL  version" in done.stdout
    assert "sha256" not in done.stdout
    assert "do not ship app-release.apk: 1 of" in done.stderr
    assert not record.exists()


def test_a_check_that_never_started_takes_the_old_record_away_too(
    apk: Path, pins: Path, tmp_path: Path
) -> None:
    record: Path = tmp_path / "release.json"
    record.write_text("{}", encoding="utf-8")
    done: subprocess.CompletedProcess[str] = run(
        "check", apk, "--expect", pins, "--newer-than", "", "--record", record
    )
    assert done.returncode == 2
    assert not record.exists()


def test_the_record_never_replaces_what_is_checked(apk: Path, pins: Path, tmp_path: Path) -> None:
    link: Path = tmp_path / "release.json"
    link.hardlink_to(apk)
    for record in (apk, pins, link):
        before: bytes = record.read_bytes()
        done: subprocess.CompletedProcess[str] = run(
            "check", apk, "--expect", pins, "--newer-than", "11", "--record", record
        )
        assert done.returncode == 2
        assert "itself" in done.stderr
        assert record.read_bytes() == before


def test_a_record_that_cannot_be_written(apk: Path, pins: Path, tmp_path: Path) -> None:
    for record in (tmp_path, tmp_path / "nowhere" / "release.json"):
        done: subprocess.CompletedProcess[str] = run(
            "check", apk, "--expect", pins, "--newer-than", "11", "--record", record
        )
        assert done.returncode == 2
        assert "could not be" in done.stderr
        assert "Traceback" not in done.stderr
    assert sorted(tmp_path.iterdir()) == sorted([apk, pins])


def test_an_option_wins_over_the_file(apk: Path, pins: Path) -> None:
    done: subprocess.CompletedProcess[str] = run(
        "check", apk, "--expect", pins, "--first-release", "--package", "com.example.other"
    )
    assert done.returncode == 1
    assert f"{PACKAGE}, not com.example.other" in done.stdout


def test_a_file_that_is_no_apk_was_not_checked(pins: Path, tmp_path: Path) -> None:
    broken: Path = tmp_path / "broken.apk"
    broken.write_bytes(build()[:500])
    done: subprocess.CompletedProcess[str] = run(
        "check", broken, "--expect", pins, "--first-release"
    )
    assert done.returncode == 2
    assert "was not checked: it is not a complete zip file" in done.stderr


@pytest.mark.parametrize(
    "arguments",
    [
        # Nothing to compare the version with: an update feed that did not answer must not pass.
        (),
        ("--newer-than", ""),
        ("--newer-than", "-1"),
        ("--newer-than", "1.2"),
        ("--newer-than", "11", "--first-release"),
        ("--newer-than", "11", "--certificate", "abc"),
        ("--newer-than", "11", "--page-size", "1000"),
        ("--newer-than", "11", "--page-size", "0"),
        ("--newer-than", "11", "--expect", "/nowhere/apk.json"),
    ],
)
def test_wrong_use_is_never_a_pass(apk: Path, pins: Path, arguments: tuple[str, ...]) -> None:
    done: subprocess.CompletedProcess[str] = run("check", apk, "--expect", pins, *arguments)
    assert done.returncode == 2
    assert done.stdout == ""


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{}", "which package"),
        ('{"package": "a.b"}', "who must have signed"),
        ('{"package": "a.b", "certificates": []}', "who must have signed"),
        ('{"package": "a.b", "certificate": "x"}', "a key this check does not know: certificate"),
        ('{"package": "a.b", "certificates": "x"}', "not a list of names"),
        ('{"package": "a.b", "min_sdk": "26"}', "who must have signed"),
        ("[]", "not a JSON object"),
        ("{", "could not be read"),
    ],
)
def test_a_wrong_file_of_expectations(apk: Path, tmp_path: Path, content: str, reason: str) -> None:
    path: Path = tmp_path / "wrong.json"
    path.write_text(content, encoding="utf-8")
    done: subprocess.CompletedProcess[str] = run("check", apk, "--expect", path, "--first-release")
    assert done.returncode == 2
    assert reason in done.stderr


@pytest.mark.parametrize(
    ("key", "value"),
    [("min_sdk", "26"), ("max_bytes", True), ("allow_debuggable", 1), ("abis", [1])],
)
def test_a_value_of_the_wrong_kind(apk: Path, pins: Path, key: str, value: object) -> None:
    content: dict[str, object] = json.loads(pins.read_text(encoding="utf-8"))
    pins.write_text(json.dumps({**content, key: value}), encoding="utf-8")
    done: subprocess.CompletedProcess[str] = run("check", apk, "--expect", pins, "--first-release")
    assert done.returncode == 2
    assert key in done.stderr


def test_a_version_name_that_the_terminal_cannot_show(pins: Path, tmp_path: Path) -> None:
    apk: Path = tmp_path / "app-release.apk"
    apk.write_bytes(build(App(version_name="1.2.0 \u03b2")))
    done: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-m", "uppercut_apk_release_check", "check", str(apk), "--expect", str(pins), "--first-release"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        check=False,
        timeout=60,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert "12 (1.2.0 \\u03b2), the first release" in done.stdout
