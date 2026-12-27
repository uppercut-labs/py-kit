"""Stopping a run stops everything it started."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest

from uppercut_agent_cli_run import AgentRun, run_agent

from .conftest import FakeCli


IS_WINDOWS: Final[bool] = sys.platform == "win32"
KILLED: Final[int] = 1 if sys.platform == "win32" else -signal.SIGKILL
STOPS: Final[list[int]] = (
    [signal.CTRL_BREAK_EVENT] if sys.platform == "win32" else [signal.SIGTERM, signal.SIGINT, signal.SIGHUP]
)


def test_a_run_past_its_limit_is_stopped_with_what_it_said(fake: FakeCli, tmp_path: Path) -> None:
    child_file: Path = tmp_path / "child"
    partial: Path = tmp_path / "partial.jsonl"
    partial.write_text(
        '{"type":"assistant","session_id":"s","message":{"id":"m1","model":"model-a",'
        '"content":[{"type":"text","text":"Half way."}],"usage":{"input_tokens":7,"output_tokens":1}}}\n',
        encoding="utf-8",
    )
    fake.plan(child_file=str(child_file), sleep=600)
    plan: dict[str, object] = json.loads(fake.plan_file.read_text(encoding="utf-8"))
    fake.plan_file.write_text(json.dumps({**plan, "stream": str(partial)}), encoding="utf-8")
    run: AgentRun = _run(fake, timeout_seconds=2, grace_seconds=5)
    assert run.status == "timed-out" and not run.ok
    assert run.text == "Half way." and run.session_id == "s"
    assert run.usage_covers == "partial-run" and run.usage is not None and run.usage.input_tokens == 7
    assert run.duration_seconds < 20
    assert _is_gone(int(child_file.read_text(encoding="utf-8")))


def test_a_cli_that_ignores_the_soft_signal_is_killed_with_its_commands(fake: FakeCli, tmp_path: Path) -> None:
    child_file: Path = tmp_path / "child"
    fake.plan(child_file=str(child_file), sleep=600, ignore_sigterm=True)
    run: AgentRun = _run(fake, timeout_seconds=2, grace_seconds=0.5)
    assert run.status == "timed-out" and run.exit_code == KILLED
    assert _is_gone(int(child_file.read_text(encoding="utf-8")))


def test_a_command_started_after_the_soft_signal_ends_too(fake: FakeCli, tmp_path: Path) -> None:
    child_file: Path = tmp_path / "late-child"
    fake.plan(late_child_file=str(child_file), sleep=600)
    run: AgentRun = _run(fake, timeout_seconds=2, grace_seconds=1)
    assert run.status == "timed-out" and run.exit_code == KILLED
    assert _is_gone(int(child_file.read_text(encoding="utf-8")))


def test_cancel_stops_the_run(fake: FakeCli) -> None:
    fake.plan(sleep=600)
    cancel: threading.Event = threading.Event()
    threading.Timer(1, cancel.set).start()
    run: AgentRun = _run(fake, timeout_seconds=60, cancel=cancel)
    assert run.status == "cancelled" and run.duration_seconds < 20


def test_too_much_output_stops_the_run(fake: FakeCli) -> None:
    fake.plan(flood=True)
    run: AgentRun = _run(fake, timeout_seconds=60, max_output_bytes=1_000_000)
    assert run.status == "output-limit" and run.duration_seconds < 30


def test_an_error_in_the_callers_callback_stops_the_run_and_comes_back(fake: FakeCli, tmp_path: Path) -> None:
    child_file: Path = tmp_path / "child"
    fake.plan(stream="claude-finished", child_file=str(child_file), sleep=600)

    def refuse(event: Mapping[str, object]) -> None:
        raise RuntimeError(f"saw {event['type']}")

    with pytest.raises(RuntimeError, match="saw system"):
        run_agent(
            "claude",
            "hi",
            model="m",
            effort="low",
            timeout_seconds=60,
            grace_seconds=2,
            cwd=fake.work,
            env=fake.env,
            on_event=refuse,
        )
    assert _is_gone(int(child_file.read_text(encoding="utf-8")))


def test_a_missing_cli_is_a_result(fake: FakeCli) -> None:
    run: AgentRun = run_agent(
        "claude",
        "hi",
        model="m",
        effort="low",
        timeout_seconds=5,
        cwd=fake.work,
        env={"PATH": "/nowhere"},
    )
    assert run.status == "not-started" and run.error is not None and "not installed" in run.error


def test_the_command_line_prints_the_answer_and_a_plain_exit_code(
    fake: FakeCli,
) -> None:
    fake.plan(stream="codex-finished")
    done: subprocess.CompletedProcess[str] = _command(
        fake, "codex", "--model", "m", "--effort", "low", "--timeout", "30"
    )
    assert (done.returncode, done.stdout) == (0, "All done.\n")
    assert fake.record["stdin"] == "say hé"
    assert "not allowed: /bin/bash" in done.stderr
    as_json: subprocess.CompletedProcess[str] = _command(
        fake,
        "codex",
        "--model",
        "m",
        "--effort",
        "low",
        "--timeout",
        "30",
        "--json",
        "--",
        "--oss",
    )
    assert json.loads(as_json.stdout)["usage"]["input_tokens"] == 300
    assert "--oss" in fake.argv
    fake.plan(stream="codex-rate-limited", exit=1)
    assert _command(fake, "codex", "--model", "m", "--effort", "low", "--timeout", "30").returncode == 75
    unnamed: subprocess.CompletedProcess[str] = _command(fake, "codex", "--model", "m", "--timeout", "30")
    assert unnamed.returncode == 2 and "--effort" in unnamed.stderr


@pytest.mark.parametrize("number", STOPS)
def test_stopping_the_command_line_stops_the_agent(fake: FakeCli, tmp_path: Path, number: int) -> None:
    child_file: Path = tmp_path / "child"
    fake.plan(child_file=str(child_file), sleep=600)
    process: subprocess.Popen[bytes] = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uppercut_agent_cli_run",
            "claude",
            "--model",
            "m",
            "--effort",
            "low",
            "--timeout",
            "60",
        ],
        cwd=fake.work,
        env=fake.env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    assert process.stdin is not None
    process.stdin.write(b"hi")
    process.stdin.close()
    _wait_for(child_file)
    process.send_signal(number)
    assert process.wait(timeout=30) == 130
    assert _is_gone(int(child_file.read_text(encoding="utf-8")))


def _run(
    fake: FakeCli,
    *,
    timeout_seconds: float,
    grace_seconds: float = 2,
    cancel: threading.Event | None = None,
    max_output_bytes: int = 100_000_000,
) -> AgentRun:
    return run_agent(
        "claude",
        "hi",
        model="m",
        effort="low",
        timeout_seconds=timeout_seconds,
        grace_seconds=grace_seconds,
        cwd=fake.work,
        env=fake.env,
        cancel=cancel,
        max_output_bytes=max_output_bytes,
    )


def _command(fake: FakeCli, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "uppercut_agent_cli_run", *args],
        input="say hé",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=fake.work,
        env=fake.env,
        timeout=60,
    )


def _wait_for(path: Path) -> None:
    for _ in range(200):
        if path.exists() and path.read_text(encoding="utf-8"):
            return
        time.sleep(0.05)
    raise AssertionError(f"{path} never appeared")


def _is_gone(pid: int) -> bool:
    for _ in range(100):
        if IS_WINDOWS:
            listed: str = subprocess.run(
                ["tasklist", "/NH", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=True
            ).stdout
            if str(pid) not in listed:
                return True
            time.sleep(0.05)
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        state: subprocess.CompletedProcess[str] = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        if state.stdout.strip().startswith("Z"):
            return True  # Ended, and waiting for its new parent to notice.
        time.sleep(0.05)
    return False
