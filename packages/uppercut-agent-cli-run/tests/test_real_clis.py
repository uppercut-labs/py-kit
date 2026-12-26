"""The installed CLIs themselves, talking to a stand-in API on loopback. No account, no model, no cost.

Set AGENT_CLI_RUN_REAL_CLIS to a folder that holds `claude`, `codex` and `grok` (an npm `node_modules/.bin` will do).
Run it after a CLI update: it says which flags or output shapes moved. Antigravity cannot be pointed at another API,
so it has no test here.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from uppercut_agent_cli_run import Access, AgentRun, CliName, run_agent

from .stand_in_api import StandIn, serving

CLI_FOLDER: Final[str | None] = os.environ.get("AGENT_CLI_RUN_REAL_CLIS")
MODELS: Final[Mapping[CliName, str]] = {
    "claude": "claude-haiku-5-5",
    "codex": "model-b",
    "grok": "model-c",
}
SHELL_TOOLS: Final[Mapping[CliName, str]] = {
    "claude": "Bash",
    "codex": "exec_command",
    "grok": "run_terminal_command",
}
CODEX_CONFIG: Final[str] = """model_provider = "stand-in"
[model_providers.stand-in]
name = "stand-in"
base_url = "{url}/v1"
wire_api = "responses"
env_key = "CODEX_API_KEY"
"""
GROK_CONFIG: Final[str] = """[model.model-c]
model = "model-c"
base_url = "{url}/v1"
env_key = "XAI_API_KEY"
api_backend = "messages"
context_window = 128000
[[model.model-c.reasoning_efforts]]
id = "low"
value = "low"
"""

pytestmark: Final[pytest.MarkDecorator] = pytest.mark.skipif(
    CLI_FOLDER is None, reason="AGENT_CLI_RUN_REAL_CLIS is not set"
)


@dataclass(frozen=True)
class Bench:
    """A home of its own, a git folder to work in, and the API."""

    home: Path
    work: Path
    api: StandIn

    def run(
        self,
        cli: CliName,
        command: str,
        *,
        access: Access = "read",
        resume: str | None = None,
        schema: Mapping[str, object] | None = None,
        extra_args: Sequence[str] = (),
        timeout_seconds: float = 60,
        grace_seconds: float = 15,
    ) -> AgentRun:
        self.api.tool_name = SHELL_TOOLS[cli]
        self.api.tool_input = {"cmd": command} if cli == "codex" else {"command": command, "description": "a command"}
        env: dict[str, str] = {
            "PATH": os.pathsep.join((CLI_FOLDER or "", os.environ["PATH"])),
            "HOME": str(self.home),
            "ANTHROPIC_BASE_URL": self.api.url,
            "ANTHROPIC_API_KEY": "stand-in",
            "CODEX_API_KEY": "stand-in",
            "XAI_API_KEY": "stand-in",
            "GROK_MODELS_BASE_URL": f"{self.api.url}/v1",
            "GROK_XAI_API_BASE_URL": f"{self.api.url}/v1",
            "GROK_TELEMETRY_ENABLED": "false",
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }
        return run_agent(
            cli,
            "do the thing",
            model=MODELS[cli],
            effort="low",
            timeout_seconds=timeout_seconds,
            grace_seconds=grace_seconds,
            cwd=self.work,
            env=env,
            access=access,
            resume=resume,
            schema=schema,
            extra_args=extra_args,
        )


@pytest.fixture
def bench(tmp_path: Path) -> Iterator[Bench]:
    home: Path = tmp_path / "home"
    work: Path = tmp_path / "work"
    for folder in (home / ".codex", home / ".grok", work):
        folder.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    api: StandIn = StandIn()
    with serving(api):
        (home / ".codex" / "config.toml").write_text(CODEX_CONFIG.format(url=api.url), encoding="utf-8")
        (home / ".grok" / "config.toml").write_text(GROK_CONFIG.format(url=api.url), encoding="utf-8")
        yield Bench(home=home, work=work, api=api)


@pytest.mark.parametrize("cli", MODELS)
def test_a_turn_finishes_with_the_named_model_and_effort(bench: Bench, cli: CliName) -> None:
    run: AgentRun = bench.run(cli, "echo hello")
    assert run.ok, (run.status, run.error, run.stderr[-500:])
    assert run.text == "All done." and run.session_id and run.usage_covers == "run"
    assert run.usage is not None and run.usage.cache_read_tokens in (60, 100)
    assert bench.api.efforts(MODELS[cli]) == {"low"}


@pytest.mark.parametrize("cli", MODELS)
@pytest.mark.parametrize("access", ["read", "edit"])
def test_a_command_nobody_allowed_does_not_run(bench: Bench, cli: CliName, access: Access) -> None:
    # Not under /tmp: Codex's workspace-write sandbox lets commands write there too.
    outside: Path = Path("/var/tmp") / f"agent-cli-run-{os.getpid()}.txt"
    run: AgentRun = bench.run(cli, f'python3 -c \'open("{outside}", "w")\'', access=access)
    wrote: bool = outside.exists()
    outside.unlink(missing_ok=True)
    assert not wrote
    assert run.status in ("finished", "failed")
    if cli != "codex":  # Its sandbox lets the command start and refuses the write.
        assert run.denied_actions


@pytest.mark.parametrize("cli", ["codex", "grok"])  # Claude Code refuses to skip its checks as root.
def test_the_checks_are_off_only_when_the_call_says_so(bench: Bench, cli: CliName) -> None:
    outside: Path = bench.home / "outside.txt"
    run: AgentRun = bench.run(cli, f'python3 -c \'open("{outside}", "w")\'', access="skip-permission-checks")
    assert run.ok, run.error
    assert outside.exists()


@pytest.mark.parametrize("cli", MODELS)
def test_a_session_can_be_resumed(bench: Bench, cli: CliName) -> None:
    first: AgentRun = bench.run(cli, "echo hello")
    second: AgentRun = bench.run(cli, "echo hello", resume=first.session_id)
    assert second.ok, (second.error, second.stderr[-500:])
    assert second.session_id == first.session_id
    assert first.usage is not None and second.usage is not None
    if cli == "codex":
        assert second.usage_covers == "conversation"
        assert second.usage.output_tokens > first.usage.output_tokens
    else:
        assert second.usage_covers == "run" and second.usage.output_tokens <= first.usage.output_tokens


@pytest.mark.parametrize("cli", MODELS)
def test_a_schema_is_accepted_and_a_plain_answer_does_not_pass_for_one(bench: Bench, cli: CliName) -> None:
    schema: Mapping[str, object] = {
        "type": "object",
        "properties": {"a": {"type": "string"}},
        "required": ["a"],
        "additionalProperties": False,
    }
    run: AgentRun = bench.run(cli, "echo hello", schema=schema)
    assert run.status == "failed" and run.structured is None
    assert "unknown option" not in run.stderr and "unexpected argument" not in run.stderr


@pytest.mark.parametrize("cli", MODELS)
@pytest.mark.parametrize("grace_seconds", [0, 15])
def test_the_agents_own_commands_end_with_the_run(bench: Bench, cli: CliName, grace_seconds: float) -> None:
    marker: Path = bench.work / f"marker-{grace_seconds}"
    marker.write_text("", encoding="utf-8")
    allow: Mapping[CliName, tuple[str, ...]] = {
        "claude": ("--allowedTools", "Bash"),
        "codex": (),
        "grok": ("--allow", "Bash"),
    }
    started: Path = bench.work / "started"
    run: AgentRun = bench.run(
        cli,
        f"touch {started}; tail -f {marker}",
        access="edit",
        extra_args=allow[cli],
        timeout_seconds=10,
        grace_seconds=grace_seconds,
    )
    assert run.status == "timed-out" and started.exists()
    left: subprocess.CompletedProcess[str] = subprocess.run(
        ["pgrep", "-f", f"^tail -f {marker}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert left.stdout == ""
