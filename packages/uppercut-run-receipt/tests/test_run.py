"""Writing receipts around real runs, through the library and the command."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

import pytest

from uppercut_run_receipt import (
    CleanSource,
    DirtySource,
    Receipt,
    ReceiptError,
    UnknownSource,
    parse_receipt,
    read_source,
    start_run,
    verify_receipt,
)
from uppercut_run_receipt.cli import main

from .shared_cases import build_repository, git

SOURCE_FOLDER: Final[Path] = Path(__file__).resolve().parents[1] / "src"
# Without a group of its own, the test run would get its Ctrl+Break too.
NEW_GROUP: Final[int] = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder: Path = tmp_path / "home" / "film"
    build_repository(
        folder, [{"write": "scene.txt", "text": "one\n"}, {"write": ".gitignore", "text": "out/\n"}, {"commit": True}]
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.chdir(folder)
    return folder


def record(*more: str, command: list[str]) -> list[str]:
    return ["record", "--run", "render", "--out", "out/receipt.json", *more, "--", *command]


def test_an_output_of_an_earlier_run_is_not_taken_for_this_one(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "out/frames").mkdir(parents=True)
    for name in ("film.txt", "frames/1.txt"):
        (project / "out" / name).write_text("an earlier run\n", encoding="utf-8")
    assert main(record("--output", "out", command=["sh", "-c", "echo 2 > out/frames/2.txt; touch out/film.txt"])) == 0
    assert "this run did not write frames/1.txt" in capsys.readouterr().err
    receipt: Receipt = parse_receipt(json.loads((project / "out/receipt.json").read_text(encoding="utf-8")))
    assert json.loads(receipt.details_json or "") == {"exitCode": 0, "notWritten": ["frames/1.txt"]}


def test_a_run_that_passed_and_wrote_nothing_gets_no_receipt(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "out/frames").mkdir(parents=True)
    assert main(record("--output", "out/frames", command=["true"])) == 2
    assert "out/frames holds no file" in capsys.readouterr().err
    assert not (project / "out/receipt.json").exists()


def test_a_recorded_run_can_be_verified(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script: str = "mkdir -p out/frames && cp scene.txt out/film.txt && echo 1 > out/frames/1.txt"
    arguments: list[str] = record(
        "--input", "scene.txt", "--output", "out", "--tool", "git=git --version", command=["sh", "-c", script]
    )
    assert main(arguments) == 0
    receipt: Receipt = parse_receipt(json.loads((project / "out/receipt.json").read_text(encoding="utf-8")))
    assert receipt.source == CleanSource(git(project, "rev-parse", "HEAD").strip())
    assert [record.path for record in receipt.outputs] == ["film.txt", "frames/1.txt"]
    assert [record.path for record in receipt.inputs] == ["scene.txt"]
    assert dict(receipt.tools)["git"].startswith("git version ")
    assert (receipt.passed, receipt.details_json) == (True, '{"exitCode": 0}')
    assert main(["verify", "out/receipt.json", "--strict", "--require-clean", "--inputs", "."]) == 0
    assert "true: render passed on commit" in capsys.readouterr().out
    (project / "out/film.txt").write_text("two\n", encoding="utf-8")
    assert main(["verify", "out/receipt.json"]) == 1
    out: str = capsys.readouterr().out
    assert "changed      film.txt has changed since the run" in out
    assert "NOT TRUE" in out


def test_the_state_is_the_one_before_the_run(project: Path) -> None:
    assert main(record(command=["sh", "-c", "echo two > scene.txt"])) == 0
    assert isinstance(verify_receipt(project / "out/receipt.json").receipt.source, CleanSource)
    assert main(record(command=["true"])) == 0
    assert isinstance(verify_receipt(project / "out/receipt.json").receipt.source, DirtySource)
    assert main(["verify", "out/receipt.json"]) == 0
    assert main(["verify", "out/receipt.json", "--require-clean"]) == 1


def test_a_failed_run_is_recorded_and_its_exit_code_kept(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(record("--output", "out/film.txt", command=["sh", "-c", "exit 7"])) == 7
    assert verify_receipt(project / "out/receipt.json").receipt.details_json == '{"exitCode": 7}'
    assert main(["verify", "out/receipt.json"]) == 1
    assert "failed       render did not pass" in capsys.readouterr().out
    if os.name != "nt":
        assert main(record(command=["sh", "-c", "kill -TERM $$"])) == 143


def test_a_run_that_passed_without_its_output_gets_no_receipt(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(record(command=["true"])) == 0
    assert main(record("--output", "out/film.txt", command=["true"])) == 2
    assert f"{Path('out/film.txt')} is not there" in capsys.readouterr().err
    # The earlier receipt is gone too, or it would pass for this run's.
    assert not (project / "out/receipt.json").exists()
    assert main(["verify", "out/receipt.json"]) == 2


@pytest.mark.parametrize(
    ("more", "said"),
    [
        (["--input", "gone.txt"], "gone.txt is not there"),
        (["--tool", "x=no-such-tool --version"], "could not start no-such-tool"),
        (["--tool", "x=false"], "gave no version"),
        (["--tool", "git"], "write NAME=COMMAND"),
        (["--path", "gmae"], "gmae is not in"),
        (["--run", "My Render"], "run: is not in the expected form"),
    ],
)
def test_what_is_wrong_is_said_before_the_run_starts(
    project: Path, capsys: pytest.CaptureFixture[str], more: list[str], said: str
) -> None:
    assert main(record(*more, command=["touch", "ran"])) == 2
    assert said in capsys.readouterr().err
    assert not (project / "ran").exists()


def test_a_command_that_cannot_start(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(record(command=["no-such-command"])) == 2
    assert "could not start no-such-command" in capsys.readouterr().err


def test_no_home_folder_or_project_path_is_written(project: Path, tmp_path: Path) -> None:
    outside: Path = tmp_path / "home" / "disc.iso"
    outside.write_text("two\n", encoding="utf-8")
    receipt_file: Path = project / "out" / "receipt.json"
    start_run(
        receipt_file,
        "render",
        root=project,
        command=["render", str(project / "scene.txt"), f"--cache={tmp_path}/home/.cache"],
        tools={"renderer": f"{tmp_path}/home/bin/renderer 1.0"},
        inputs=[outside, "scene.txt"],
    ).finish(passed=True, details={"log": [f"wrote {project}/out"]})
    text: str = receipt_file.read_text(encoding="utf-8")
    assert str(tmp_path) not in text
    receipt: Receipt = parse_receipt(json.loads(text))
    assert receipt.command == ("render", f".{os.sep}scene.txt", "--cache=~/.cache")
    assert dict(receipt.tools)["renderer"] == "~/bin/renderer 1.0"
    assert [(record.path, record.is_outside) for record in receipt.inputs] == [("disc.iso", True), ("scene.txt", False)]
    assert verify_receipt(receipt_file, inputs_root=project).unchecked_inputs == ("disc.iso",)


def test_outputs_stay_in_the_receipts_folder_and_details_must_be_json(project: Path) -> None:
    file: Path = project / "out" / "receipt.json"
    with pytest.raises(ReceiptError, match="is not in the receipt's folder"):
        start_run(file, "render", root=project).finish(passed=True, outputs=["scene.txt"])
    with pytest.raises(ReceiptError, match=r"result\.details"):
        start_run(file, "render", root=project).finish(passed=True, details={"rate": float("nan")})
    assert not file.exists()


def test_an_interrupted_run_leaves_no_receipt(project: Path) -> None:
    assert main(record(command=["true"])) == 0
    started: Path = project / "out" / "started"
    with subprocess.Popen(
        [sys.executable, "-m", "uppercut_run_receipt", *record(command=["sh", "-c", f"touch '{started.as_posix()}'; exec sleep 60"])],
        env={**os.environ, "PYTHONPATH": str(SOURCE_FOLDER)},
        start_new_session=True,
        creationflags=NEW_GROUP,
        stderr=subprocess.PIPE,
    ) as running:
        deadline: float = time.monotonic() + 20
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if sys.platform == "win32":
            running.send_signal(signal.CTRL_BREAK_EVENT)
            assert running.wait(timeout=20) != 0
        else:
            os.killpg(running.pid, signal.SIGINT)
            assert running.wait(timeout=20) == 130
    assert not (project / "out/receipt.json").exists()


def test_a_git_hooks_variables_do_not_change_the_answer(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other: Path = tmp_path / "other"
    build_repository(other, [{"write": "a.txt", "text": "one\n"}, {"commit": True}])
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert read_source(project) == CleanSource(git(project, "rev-parse", "HEAD").strip())


def test_git_missing_is_unknown(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(project))
    source: object = read_source(project)
    assert isinstance(source, UnknownSource)
    assert source.reason.startswith("git status failed: ")


def test_changes_inside_a_nested_repository_show_and_change_the_digest(project: Path) -> None:
    build_repository(project / "engine", [{"write": "a.txt", "text": "one\n"}, {"commit": True}])
    digests: set[str] = set()
    for text in ("one\n", "two\n", "three\n"):
        (project / "engine" / "a.txt").write_text(text, encoding="utf-8")
        source: object = read_source(project)
        assert isinstance(source, DirtySource)
        assert source.changes == ("engine",)
        digests.add(source.digest)
    assert len(digests) == 3


def test_reading_the_state_leaves_the_repository_alone(project: Path) -> None:
    os.utime(project / "scene.txt", (1, 1))
    index: bytes = (project / ".git" / "index").read_bytes()
    read_source(project)
    assert (project / ".git" / "index").read_bytes() == index


@pytest.mark.parametrize("text", ["", "{", '{"schema": "run-receipt/1"', "[]"])
def test_a_cut_off_receipt_is_refused(tmp_path: Path, text: str, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "receipt.json").write_text(text, encoding="utf-8")
    assert main(["verify", str(tmp_path / "receipt.json")]) == 2
    assert capsys.readouterr().err.startswith("run-receipt: ")
