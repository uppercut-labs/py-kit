"""What a call must say, and the command line that comes out of it."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Final, get_args

import pytest

from uppercut_agent_cli_run import Access, AgentRun, CallRefused, CliName, agent_environment, run_agent

from .conftest import FakeCli

FINISHED: Final[dict[CliName, str]] = {
    "claude": "claude-finished",
    "codex": "codex-finished",
    "grok": "grok-finished",
    "agy": "agy-finished",
}
LOOSENING: Final[tuple[str, ...]] = (
    "--dangerously-skip-permissions",
    "--allow-dangerously-skip-permissions",
    "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-hook-trust",
    "--always-approve",
    "--yolo",
    "--force",
    "--trust",
    "--skip-git-repo-check",
    "--ignore-rules",
    "bypassPermissions",
    "danger-full-access",
)


def test_a_call_without_model_effort_or_limit_does_not_start(fake: FakeCli) -> None:
    fake.plan(stream="claude-finished")
    with pytest.raises(TypeError, match="model"):
        run_agent("claude", "hi", effort="low", timeout_seconds=5)  # type: ignore[call-arg]  # the point of the test
    with pytest.raises(TypeError, match="effort"):
        run_agent("claude", "hi", model="m", timeout_seconds=5)  # type: ignore[call-arg]  # the point of the test
    with pytest.raises(TypeError, match="timeout_seconds"):
        run_agent("claude", "hi", model="m", effort="low")  # type: ignore[call-arg]  # the point of the test
    assert not fake.record_file.exists()


@pytest.mark.parametrize(
    ("model", "effort", "timeout_seconds", "message"),
    [
        ("", "low", 5.0, "Name the model"),
        (" ", "low", 5.0, "Name the model"),
        ("m", "", 5.0, "Name the effort"),
        ("--yolo", "low", 5.0, "not a model name"),
        ("m", "low --yolo", 5.0, "not a effort name"),
        ("m", "banana", 5.0, "has no effort 'banana'"),
        ("m", "low", 0.0, "positive number"),
        ("m", "low", float("inf"), "positive number"),
    ],
)
def test_a_wrong_call_is_refused(fake: FakeCli, model: str, effort: str, timeout_seconds: float, message: str) -> None:
    with pytest.raises(CallRefused, match=message):
        run_agent(
            "claude",
            "hi",
            model=model,
            effort=effort,
            timeout_seconds=timeout_seconds,
            cwd=fake.work,
            env=fake.env,
        )


@pytest.mark.parametrize("cli", get_args(CliName))
@pytest.mark.parametrize("access", ["read", "edit"])
def test_no_check_is_loosened_unless_the_call_says_so(fake: FakeCli, cli: CliName, access: Access) -> None:
    fake.plan(stream=FINISHED[cli])
    run_agent(
        cli,
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        access=access,
    )
    joined: str = " ".join(fake.argv)
    assert [flag for flag in LOOSENING if flag in joined] == []


@pytest.mark.parametrize(
    ("cli", "flag"),
    [
        ("claude", "--dangerously-skip-permissions"),
        ("codex", "--dangerously-bypass-approvals-and-sandbox"),
        ("grok", "--always-approve"),
        ("agy", "--dangerously-skip-permissions"),
    ],
)
def test_the_checks_are_skipped_when_the_call_spells_it_out(fake: FakeCli, cli: CliName, flag: str) -> None:
    fake.plan(stream=FINISHED[cli])
    run_agent(
        cli,
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        access="skip-permission-checks",
    )
    assert flag in fake.argv
    assert "read-only" not in " ".join(fake.argv)


@pytest.mark.parametrize(
    ("cli", "extra"),
    [
        ("claude", ["--dangerously-skip-permissions"]),
        ("claude", ["--permission-mode=bypassPermissions"]),
        ("claude", ["--model", "other"]),
        ("codex", ["-c", "sandbox_mode=danger-full-access"]),
        ("codex", ["--config", "model_reasoning_effort=high"]),
        ("codex", ["--config=approval_policy=on-request"]),
        ("codex", ["-cmodel=other"]),
        ("codex", ["--sandbox", "danger-full-access"]),
        ("grok", ["--yolo"]),
        ("agy", ["--mode", "auto"]),
    ],
)
def test_extra_args_cannot_answer_a_question_the_call_already_answers(
    fake: FakeCli, cli: CliName, extra: list[str]
) -> None:
    with pytest.raises(CallRefused, match="its own argument"):
        run_agent(
            cli,
            "hi",
            model="m",
            effort="low",
            timeout_seconds=5,
            cwd=fake.work,
            env=fake.env,
            extra_args=extra,
        )


def test_the_prompt_goes_to_stdin_and_never_into_the_command(fake: FakeCli) -> None:
    prompt: str = "count the lighthouse steps\nwith two lines and an 'é'"
    for cli in get_args(CliName):
        fake.plan(stream=FINISHED[cli])
        run: AgentRun = run_agent(
            cli,
            prompt,
            model="m",
            effort="low",
            timeout_seconds=30,
            cwd=fake.work,
            env=fake.env,
            extra_args=["--add-dir", "/elsewhere"],
        )
        assert run.ok, run.error
        # Line by line: a single word could also stand in the path of the folder these tests run in.
        for line in prompt.splitlines():
            assert not any(line in argument for argument in (*run.argv, *fake.argv))
        assert prompt.splitlines()[0] in str(fake.record["stdin"])
        assert fake.record["cwd"] == str(fake.work.resolve())
        assert "m" in fake.argv and any("low" in argument for argument in fake.argv)


def test_codex_resume_puts_the_session_before_the_prompt_dash(fake: FakeCli) -> None:
    fake.plan(stream="codex-resumed")
    run_agent(
        "codex",
        "go on",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        resume="abc",
        extra_args=["--image", "a.png"],
    )
    assert fake.argv[:2] == ["exec", "resume"]
    assert fake.argv[-3:] == ["--", "abc", "-"]


@pytest.mark.parametrize("cli", ["grok", "agy"])
def test_leaving_user_settings_out_is_refused_where_the_cli_cannot(fake: FakeCli, cli: CliName) -> None:
    with pytest.raises(CallRefused, match="user's settings"):
        run_agent(
            cli,
            "hi",
            model="m",
            effort="low",
            timeout_seconds=5,
            cwd=fake.work,
            env=fake.env,
            ignore_user_settings=True,
        )


def test_an_api_key_in_the_environment_does_not_reach_the_cli() -> None:
    base: dict[str, str] = {
        "PATH": "/bin",
        "ANTHROPIC_API_KEY": "k",
        "anthropic_base_url": "http://x",
        "OPENAI_API_KEY": "k",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
    }
    kept: dict[str, str] = agent_environment("claude", base)
    assert "ANTHROPIC_API_KEY" not in kept and "anthropic_base_url" not in kept
    assert kept["OPENAI_API_KEY"] == "k"
    assert kept["CLAUDE_CODE_OAUTH_TOKEN"] == "t"
    assert "OPENAI_API_KEY" not in agent_environment("codex", base)
    assert agent_environment("claude", base, keep_api_keys=True)["ANTHROPIC_API_KEY"] == "k"


def test_a_nested_run_does_not_get_the_outer_sessions_variables() -> None:
    session: dict[str, str] = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SESSION_ID": "s",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "CLAUDE_CONFIG_DIR": "/c",
    }
    kept: dict[str, str] = agent_environment("codex", session)
    assert "CLAUDECODE" not in kept and "CLAUDE_CODE_SESSION_ID" not in kept
    assert kept["CLAUDE_CODE_OAUTH_TOKEN"] == "t" and kept["CLAUDE_CONFIG_DIR"] == "/c"
    outside: dict[str, str] = {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "9"}
    assert agent_environment("claude", outside)["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "9"


def test_a_stream_file_is_never_overwritten(fake: FakeCli, tmp_path: Path) -> None:
    fake.plan(stream="claude-finished")
    kept: Path = tmp_path / "run.jsonl"
    run: AgentRun = run_agent(
        "claude",
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        stream_path=kept,
    )
    assert run.stream_path == kept.resolve()
    first: str = kept.read_text(encoding="utf-8")
    assert '"type": "result"' in first
    with pytest.raises(CallRefused, match="exists"):
        run_agent(
            "claude",
            "hi",
            model="m",
            effort="low",
            timeout_seconds=30,
            cwd=fake.work,
            env=fake.env,
            stream_path=kept,
        )
    assert kept.read_text(encoding="utf-8") == first


def test_a_run_that_did_not_start_leaves_no_stream_file(fake: FakeCli, tmp_path: Path) -> None:
    kept: Path = tmp_path / "run.jsonl"
    run: AgentRun = run_agent(
        "claude",
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        wrapper=["no-such-wrapper"],
        stream_path=kept,
    )
    assert run.status == "not-started" and not kept.exists()


def test_a_wrapper_goes_in_front_of_the_command(fake: FakeCli) -> None:
    fake.plan(stream="codex-finished")
    start: str = "import subprocess, sys; sys.exit(subprocess.run(sys.argv[1:]).returncode)"
    wrapper: list[str] = [sys.executable, "-c", start]
    run: AgentRun = run_agent(
        "codex",
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        wrapper=wrapper,
    )
    assert run.ok and run.argv[:4] == (*wrapper, shutil.which("codex", path=str(fake.bin_dir)))


def test_a_command_script_gets_no_argument_that_cmd_would_misread(
    fake: FakeCli,
) -> None:
    script: Path = fake.bin_dir / "claude.cmd"
    script.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    schema: dict[str, object] = {"type": "object"}
    with pytest.raises(CallRefused, match="command script"):
        run_agent(
            "claude",
            "hi",
            model="m",
            effort="low",
            timeout_seconds=5,
            cwd=fake.work,
            env=fake.env,
            executable=script,
            schema=schema,
        )
