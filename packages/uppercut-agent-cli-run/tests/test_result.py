"""One result shape from four kinds of output."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeAlias

import pytest

from uppercut_agent_cli_run import AgentRun, CliName, StreamReading, Usage, read_stream, run_agent

from .conftest import STREAMS, FakeCli

RunFake: TypeAlias = Callable[[CliName], AgentRun]


def test_every_cli_gives_the_same_shape(fake: FakeCli, run_fake: RunFake) -> None:
    for cli, stream in (
        ("claude", "claude-finished"),
        ("codex", "codex-finished"),
        ("grok", "grok-finished"),
        ("agy", "agy-finished"),
    ):
        fake.plan(stream=stream)
        run: AgentRun = run_fake(cli)  # type: ignore[arg-type]  # a tuple of plain strings
        assert (run.status, run.text, run.ok, run.error) == (
            "finished",
            "All done.",
            True,
            None,
        )
        assert run.session_id is not None and run.usage_covers == "run"
        assert run.usage is not None and run.usage.output_tokens > 0


@pytest.mark.parametrize("character", ["\u2028", "\u2029", "\u0085", "\x0c", "\r"])
def test_a_line_ends_only_at_a_line_feed(character: str) -> None:
    # JSON lets a text hold these as they are, except the last two, and Codex writes them so.
    answer: str = f"The answer is{character} 42."
    said: list[dict[str, object]] = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Let me look."}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ]
    text: str = "\r\n".join(json.dumps(event, ensure_ascii=False) for event in said)
    assert read_stream("codex", text).text == answer


def test_cached_input_is_never_counted_twice(fake: FakeCli, run_fake: RunFake) -> None:
    # Codex counts it inside input_tokens; Antigravity, Claude Code and Grok beside it.
    fake.plan(stream="codex-finished")
    assert run_fake("codex").usage_by_model == {
        "model-x": Usage(
            input_tokens=300,
            cache_read_tokens=100,
            output_tokens=60,
            reasoning_tokens=20,
        )
    }
    fake.plan(stream="agy-finished")
    assert run_fake("agy").usage == Usage(
        input_tokens=200, cache_read_tokens=500, output_tokens=60, reasoning_tokens=20
    )
    fake.plan(stream="claude-finished")
    claude: AgentRun = run_fake("claude")
    assert claude.usage == Usage(
        input_tokens=200,
        cache_read_tokens=60,
        cache_write_tokens=40,
        cache_write_1h_tokens=30,
        output_tokens=84,
    )
    assert claude.turns == 2 and claude.cost_usd == pytest.approx(0.00006985)


def test_subagents_are_counted_and_do_not_speak_for_the_run() -> None:
    lines: list[str] = _lines("claude-subagents")
    whole: StreamReading = read_stream("claude", "\n".join(lines))
    assert whole.usage_by_model["model-a"].output_tokens == 336, "the main loop alone is 84"
    spoken: list[str] = [
        *lines[:3],
        json.dumps(
            {
                "type": "assistant",
                "parent_tool_use_id": "toolu_1",
                "message": {
                    "id": "m9",
                    "model": "model-a",
                    "content": [{"type": "text", "text": "from below"}],
                },
            }
        ),
    ]
    assert read_stream("claude", "\n".join(spoken)).text == "Listing the files."


def test_a_resumed_run_is_not_billed_for_the_earlier_ones() -> None:
    claude: StreamReading = read_stream("claude", _text("claude-resumed"), resumed=True)
    assert claude.usage_by_model["model-a"].output_tokens == 42
    assert claude.cost_usd == pytest.approx(0.000034925)
    assert claude.usage_covers == "run"
    older: list[str] = []
    for line in _lines("claude-resumed"):
        event: dict[str, object] = json.loads(line)
        event.pop("model_usage_since_last_result", None)
        older.append(json.dumps(event))
    before: StreamReading = read_stream("claude", "\n".join(older), resumed=True)
    assert before.usage_by_model["model-a"].output_tokens == 42
    assert before.cost_usd is None, "the only cost an older release prints is the whole conversation's"
    codex: StreamReading = read_stream("codex", _text("codex-resumed"), resumed=True)
    assert codex.usage_covers == "conversation"


def test_a_stream_cut_off_still_gives_text_and_a_floor_for_usage() -> None:
    lines: list[str] = _lines("claude-finished")
    cut: str = "\n".join(lines[:3]) + '\n{"type": "assist'
    reading: StreamReading = read_stream("claude", cut)
    assert not reading.completed and reading.usage_covers == "partial-run"
    assert reading.text == "Listing the files."
    assert reading.usage_by_model["model-a"].input_tokens == 100, "one response, written in two lines"
    assert read_stream("codex", '{"type":"turn.started"}').usage_covers is None


@pytest.mark.parametrize(
    ("cli", "stream", "exit_code", "status", "message"),
    [
        ("claude", "claude-rate-limited", 1, "rate-limited", "rate limit"),
        ("claude", "claude-signed-out", 1, "failed", "logged in"),
        ("codex", "codex-rate-limited", 1, "rate-limited", "429"),
        ("grok", "grok-schema-missed", 0, "failed", "not valid JSON"),
        ("agy", "agy-failed", 1, "failed", "unknown model"),
    ],
)
def test_a_failed_run_says_why(
    fake: FakeCli,
    run_fake: RunFake,
    cli: CliName,
    stream: str,
    exit_code: int,
    status: str,
    message: str,
) -> None:
    fake.plan(stream=stream, exit=exit_code)
    run: AgentRun = run_fake(cli)
    assert run.status == status and not run.ok
    assert run.error is not None and message in run.error


def test_exit_0_without_a_finished_turn_is_a_failure(fake: FakeCli, run_fake: RunFake) -> None:
    fake.plan(stderr="Error: Not logged in.\n", exit=0)
    run: AgentRun = run_fake("codex")
    assert run.status == "failed" and run.error is not None and "Not logged in" in run.error


def test_a_blocked_action_shows_even_when_the_cli_exits_0(fake: FakeCli, run_fake: RunFake) -> None:
    fake.plan(stream="claude-finished")
    assert run_fake("claude").denied_actions == ("Bash",)
    fake.plan(stream="codex-finished")
    assert run_fake("codex").denied_actions == ("/bin/bash -lc 'touch made.txt'",)
    note: str = "permission required: Edit calc.py was not run, as a headless run cannot ask for approval\n"
    fake.plan(stream="grok-blocked", stderr=note)
    grok: AgentRun = run_fake("grok")
    assert grok.status == "failed" and grok.denied_actions == ("Edit calc.py",)
    assert grok.error is not None and "Edit calc.py" in grok.error


@pytest.mark.parametrize(
    ("cli", "stream", "stderr"),
    [
        (
            "claude",
            "claude-finished",
            "Warning: Unknown --effort value 'max' - ignoring it and using the default.",
        ),
        (
            "grok",
            "grok-finished",
            "warning: model-c has no effort levels; ignoring --effort/--reasoning-effort low",
        ),
    ],
)
def test_a_dropped_effort_is_not_ok(fake: FakeCli, run_fake: RunFake, cli: CliName, stream: str, stderr: str) -> None:
    fake.plan(stream=stream, stderr=stderr + "\n")
    run: AgentRun = run_fake(cli)
    assert run.status == "finished" and run.effort_ignored and not run.ok


def test_a_reconnect_that_worked_is_not_an_error() -> None:
    lines: list[str] = _lines("codex-finished")
    lines.insert(3, '{"type":"error","message":"Reconnecting... 1/5"}')
    assert read_stream("codex", "\n".join(lines)).error is None


def test_the_reset_time_of_a_limit_is_kept() -> None:
    event: str = '{"type":"rate_limit_event","rate_limit_info":{"status":"rejected","resetsAt":1800000000}}'
    reading: StreamReading = read_stream("claude", event + "\n" + _text("claude-rate-limited"))
    assert reading.rate_limit_resets_at == datetime.fromtimestamp(1_800_000_000, tz=timezone.utc)


def test_a_cost_the_cli_cannot_know_is_not_reported() -> None:
    unknown: str = _text("claude-finished").replace('"costBasis": "list"', '"costBasis": "unknown"')
    assert read_stream("claude", unknown).cost_usd is None
    assert read_stream("grok", _text("grok-finished")).cost_usd is None, "0 here means not known"


def test_an_answer_from_before_the_last_turn_is_kept() -> None:
    lines: list[str] = _lines("claude-finished")
    first: dict[str, object] = json.loads(lines[-1])
    first["result"] = "The tests are running."
    reading: StreamReading = read_stream("claude", "\n".join([*lines[:-1], json.dumps(first), lines[-1]]))
    assert reading.earlier_answers == ("The tests are running.",) and reading.text == "All done."
    assert reading.usage_by_model["model-a"].output_tokens == 168, "both turns"


def test_a_schema_reaches_each_cli_and_a_miss_is_a_failure(fake: FakeCli) -> None:
    schema: dict[str, object] = {"type": "object", "required": ["a"]}
    fake.plan(stream="agy-finished")
    agy: AgentRun = _with_schema(fake, "agy", schema)
    assert agy.structured == {"a": "yes"} and "--json-schema" in fake.argv
    fake.plan(stream="codex-finished")
    codex: AgentRun = _with_schema(fake, "codex", schema)
    assert codex.status == "failed" and codex.error == "the answer does not fit the schema"
    path: Path = Path(fake.argv[fake.argv.index("--output-schema") + 1])
    assert not path.exists(), "the schema file is removed after the run"


def _with_schema(fake: FakeCli, cli: CliName, schema: dict[str, object]) -> AgentRun:
    return run_agent(
        cli,
        "hi",
        model="m",
        effort="low",
        timeout_seconds=30,
        cwd=fake.work,
        env=fake.env,
        schema=schema,
    )


def _text(name: str) -> str:
    return (STREAMS / f"{name}.jsonl").read_text(encoding="utf-8")


def _lines(name: str) -> list[str]:
    return _text(name).splitlines()
