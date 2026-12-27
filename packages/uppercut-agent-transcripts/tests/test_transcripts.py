"""Reads the made-up home folder in tests/home.

The Claude Code, Codex and Grok files in it were written by the real CLIs while they talked to a stand-in API on
loopback, then trimmed; no conversation with a model is in them. The Cursor and Antigravity files are written by hand.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

import pytest

from uppercut_agent_transcripts import (
    Carry,
    Checkpoint,
    Event,
    Message,
    NewEvents,
    Session,
    SessionFile,
    Tool,
    ToolCall,
    ToolResult,
    Usage,
    UsageRecord,
    find_sessions,
    read_events,
    read_new,
    read_session,
    session_file,
    subagents_of,
    usage_by_model,
    usage_with_subagents,
)

HOME: Final[Path] = Path(__file__).parent / "home"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    copy: Path = tmp_path / "home"
    shutil.copytree(HOME, copy)
    return copy


def test_every_session_is_found_with_its_parent(home: Path) -> None:
    files: list[SessionFile] = find_sessions(home=home)
    counts: dict[Tool, tuple[int, int]] = {}
    for file in files:
        whole, children = counts.get(file.tool, (0, 0))
        counts[file.tool] = (whole + 1, children + (file.parent_id is not None))
    assert counts == {"claude": (4, 3), "codex": (5, 2), "grok": (2, 1), "cursor": (2, 1), "antigravity": (1, 0)}
    known: set[str] = {file.session_id for file in files}
    assert all(file.parent_id in known for file in files if file.parent_id is not None)
    assert [file.path.name for file in files if file.tool == "antigravity"] == ["transcript_full.jsonl"]
    for file in files:
        assert session_file(file.path, file.tool) == file


def test_the_tools_own_folder_variables_are_followed(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "nowhere"))
    assert len(find_sessions(["codex"])) == 5
    assert find_sessions(["claude"]) == []


def test_since_leaves_older_files_out(home: Path) -> None:
    files: list[SessionFile] = find_sessions(["codex"], home=home)
    old: datetime = datetime.now(timezone.utc) - timedelta(days=30)
    os.utime(files[0].path, (old.timestamp(), old.timestamp()))
    recent: list[SessionFile] = find_sessions(["codex"], home=home, since=old + timedelta(days=1))
    assert len(recent) == 4 and files[0].path not in [file.path for file in recent]
    with pytest.raises(ValueError, match="time zone"):
        find_sessions(["codex"], home=home, since=datetime(2026, 1, 1))  # noqa: DTZ001  # the point of the test


def test_the_same_story_comes_out_of_every_format(home: Path) -> None:
    for tool, prompt, answer, call in (
        ("claude", "hi", "All done.", "Task"),
        ("codex", "hi", "All done.", "spawn_agent"),
        ("grok", "hi", "All done.", "spawn_subagent"),
        ("cursor", "Tidy the notes", "Reading them.", "Read"),
        ("antigravity", "Tidy the notes", "Reading them.", "view_file"),
    ):
        session: Session = read_session(_root(home, tool))  # type: ignore[arg-type]  # a tuple of plain strings
        typed: list[str] = [
            event.text.strip() for event in session.events if isinstance(event, Message) and _is_typed(event)
        ]
        said: list[str] = [
            event.text
            for event in session.events
            if isinstance(event, Message) and event.role == "assistant" and not event.is_thinking
        ]
        assert typed[0] == prompt and session.title == prompt, tool
        assert said[-1] == answer, tool
        assert call in [event.name for event in session.events if isinstance(event, ToolCall)], tool
        assert session.skipped_lines == 0


def test_calls_and_results_belong_together(home: Path) -> None:
    for tool in ("claude", "codex", "grok"):
        session: Session = read_session(_root(home, tool))
        calls: list[str] = [event.call_id for event in session.events if isinstance(event, ToolCall)]
        results: list[str] = [event.call_id for event in session.events if isinstance(event, ToolResult)]
        assert calls and calls == results, tool


def test_a_response_written_in_several_lines_is_counted_once(home: Path) -> None:
    session: Session = read_session(_root(home, "claude"))
    records: list[UsageRecord] = [event for event in session.events if isinstance(event, UsageRecord)]
    assert len(records) == 3 and len({record.record_id for record in records}) == 2
    assert session.usage_by_model["model-a"].output_tokens == 84


def test_the_last_count_of_a_response_wins() -> None:
    lines: list[bytes] = [_claude_answer("m1", output=1), _claude_answer("m1", output=42)]
    assert usage_by_model(read_events(lines, "claude")) == {"model-a": Usage(input_tokens=10, output_tokens=42)}


def test_a_session_and_its_subagents_add_up_to_what_the_tool_says(home: Path) -> None:
    claude: SessionFile = _root(home, "claude")
    own: Mapping[str, object] = json.loads(
        next(line for line in claude.path.read_text(encoding="utf-8").splitlines() if '"cost-state"' in line)
    )["modelUsage"]["model-a"]
    usage: Usage = usage_with_subagents(claude)["model-a"]
    assert len(subagents_of(claude)) == 3
    assert (usage.input_tokens, usage.output_tokens) == (own["inputTokens"], own["outputTokens"]) == (800, 336)
    assert usage.cache_write_1h_tokens == own["cacheCreationEphemeral1hInputTokens"]


def test_grok_subagents_are_not_added_twice(home: Path) -> None:
    grok: SessionFile = _root(home, "grok")
    assert len(subagents_of(grok)) == 1
    expected: Usage = Usage(input_tokens=400, cache_read_tokens=120, cache_write_tokens=80, output_tokens=168)
    assert usage_with_subagents(grok) == {"model-c": expected}, "the turn already includes its subagent"


def test_a_subagent_that_has_only_just_begun_does_not_stop_the_count(home: Path) -> None:
    claude: SessionFile = _root(home, "claude")
    before: dict[str, Usage] = usage_with_subagents(claude)
    folder: Path = claude.path.with_suffix("") / "subagents"
    (folder / "agent-new.jsonl").write_bytes(b"")
    (folder / "agent-newer.jsonl").write_bytes(_claude_answer("m9", output=1)[:40])
    assert len(subagents_of(claude)) == 5 and usage_with_subagents(claude) == before


def test_a_subagent_beside_its_session_belongs_to_it(tmp_path: Path) -> None:
    """Where older releases of Claude Code put them."""
    folder: Path = tmp_path / ".claude/projects/-work-project"
    folder.mkdir(parents=True)
    (folder / "s.jsonl").write_bytes(_claude_user("hi") + _claude_answer("m1", output=5))
    side: bytes = _claude_user("look", isSidechain=True, agentId="a") + _claude_answer("m2", output=7)
    (folder / "agent-a.jsonl").write_bytes(side)
    parents: dict[str, str | None] = {
        file.session_id: file.parent_id for file in find_sessions(["claude"], home=tmp_path)
    }
    assert parents == {"s": None, "agent-a": "s"}
    whole: SessionFile = session_file(folder / "s.jsonl", "claude")
    assert usage_with_subagents(whole)["model-a"].output_tokens == 12


@pytest.mark.parametrize("tool", ["claude", "cursor"])
def test_folders_above_the_tools_own_do_not_make_a_subagent(home: Path, tmp_path: Path, tool: Tool) -> None:
    moved: Path = tmp_path / "subagents" / "home"
    shutil.copytree(home, moved)
    expected: set[str | None] = {file.parent_id for file in find_sessions([tool], home=home)}
    assert None in expected and {file.parent_id for file in find_sessions([tool], home=moved)} == expected


def test_a_forked_codex_session_does_not_repeat_its_parent(home: Path) -> None:
    files: list[SessionFile] = find_sessions(["codex"], home=home)
    forked: Session = next(
        session
        for session in map(read_session, files)
        if any(isinstance(event, Message) and event.inherited for event in session.events)
    )
    assert forked.parent_id in {file.session_id for file in files} and forked.parent_id != forked.session_id
    assert forked.title == "say hi from child"
    assert forked.usage_by_model["model-b"].output_tokens == 30


def test_older_codex_totals_are_not_added_up_as_if_they_were_steps(home: Path) -> None:
    older: SessionFile = next(
        file for file in find_sessions(["codex"], home=home) if b"token_usage_record" not in file.path.read_bytes()
    )
    assert older.path.read_bytes().count(b'"total_token_usage"') == 3, "one of them is a repeat"
    records: list[UsageRecord] = [event for event in read_session(older).events if isinstance(event, UsageRecord)]
    assert [record.usage.output_tokens for record in records] == [30, 30]
    assert records[0].model == "model-b" and records[0].effort == "low"
    assert usage_by_model(records)["model-b"] == Usage(
        input_tokens=300, cache_read_tokens=100, output_tokens=60, reasoning_tokens=20
    )


def test_a_codex_total_that_starts_again_is_not_negative() -> None:
    lines: list[bytes] = [_codex_total(500, 50, last=(500, 50)), _codex_total(80, 8, last=(80, 8))]
    assert usage_by_model(read_events(lines, "codex")) == {"unknown": Usage(input_tokens=580, output_tokens=58)}


def test_a_codex_total_that_starts_again_higher_is_not_negative_either() -> None:
    lines: list[bytes] = [
        _codex_total(500, 50, cached=400, last=(500, 50)),
        _codex_total(600, 60, last=(600, 60)),
    ]
    assert usage_by_model(read_events(lines, "codex")) == {
        "unknown": Usage(input_tokens=700, cache_read_tokens=400, output_tokens=110)
    }


def test_one_turn_can_be_picked_out(home: Path) -> None:
    session: Session = read_session(_root(home, "codex"))
    turns: set[str | None] = {event.turn_id for event in session.events if isinstance(event, UsageRecord)}
    assert len(turns) == 1 and None not in turns


def test_what_the_tool_wrote_itself_is_marked() -> None:
    lines: list[bytes] = [
        _claude_user("<system-reminder>be good</system-reminder>"),
        _claude_user("from a hook", isMeta=True),
        _claude_user("<command-name>/review</command-name><command-args>the diff</command-args>"),
    ]
    messages: list[Message] = [event for event in read_events(lines, "claude") if isinstance(event, Message)]
    assert [(message.injected, message.text) for message in messages][2] == (False, "/review the diff")
    assert [message.injected for message in messages] == [True, True, False]


@pytest.mark.parametrize(
    ("tool", "text"),
    [
        ("claude", "Caveat: this is only a draft"),
        ("claude", "Why does the log say <command-name>/review</command-name> here?"),
        ("codex", "# AGENTS.md is out of date, please fix it"),
    ],
)
def test_what_a_person_typed_is_not_taken_for_the_tools_words(tool: Tool, text: str) -> None:
    item: dict[str, object] = {"type": "message", "role": "user", "content": text}
    line: bytes = _claude_user(text) if tool == "claude" else _line({"type": "response_item", "payload": item})
    messages: list[Message] = [event for event in read_events([line], tool) if isinstance(event, Message)]
    assert [(message.injected, message.text) for message in messages] == [(False, text)]


def test_a_notice_from_the_tool_is_not_a_model_response() -> None:
    line: bytes = _claude_answer("m1", output=0).replace(b"model-a", b"<synthetic>")
    assert usage_by_model(read_events([line], "claude")) == {}


@pytest.mark.parametrize("tool", ["claude", "codex", "grok", "cursor", "antigravity"])
def test_reading_in_pieces_gives_the_same_events(home: Path, tool: Tool) -> None:
    for file in find_sessions([tool], home=home):
        data: bytes = file.path.read_bytes()
        file.path.write_bytes(b"")
        checkpoint: Checkpoint | None = None
        events: list[Event] = []
        for end in range(0, len(data) + 700, 700):
            file.path.write_bytes(data[:end])
            new: NewEvents = read_new(file, checkpoint)
            assert not new.restarted
            events += new.events
            checkpoint = Checkpoint.from_json(json.loads(json.dumps(asdict(new.checkpoint))))
        assert tuple(events) == read_session(file).events
        assert checkpoint is not None and checkpoint.offset == len(data)
        assert read_new(file, checkpoint).events == ()


def test_a_line_that_is_still_being_written_waits(tmp_path: Path) -> None:
    path: Path = tmp_path / "s.jsonl"
    path.write_bytes(_claude_user("one") + _claude_user("two")[:-20])
    file: SessionFile = session_file(path, "claude")
    first: NewEvents = read_new(file)
    assert [event.text for event in first.events if isinstance(event, Message)] == ["one"]
    assert read_session(file).skipped_lines == 1
    path.write_bytes(_claude_user("one") + _claude_user("two"))
    second: NewEvents = read_new(file, first.checkpoint)
    assert [event.text for event in second.events if isinstance(event, Message)] == ["two"]


def test_a_file_that_got_shorter_is_read_again(tmp_path: Path) -> None:
    path: Path = tmp_path / "s.jsonl"
    path.write_bytes(_claude_user("one") + _claude_user("two"))
    file: SessionFile = session_file(path, "claude")
    first: NewEvents = read_new(file)
    path.write_bytes(_claude_user("new"))
    second: NewEvents = read_new(file, first.checkpoint)
    assert second.restarted
    assert [event.text for event in second.events if isinstance(event, Message)] == ["new"]


def test_a_file_replaced_by_a_longer_one_is_read_again(tmp_path: Path) -> None:
    path: Path = tmp_path / "s.jsonl"
    path.write_bytes(_claude_user("one"))
    file: SessionFile = session_file(path, "claude")
    first: NewEvents = read_new(file)
    path.write_bytes(_claude_user("another first line") + _claude_user("two"))
    second: NewEvents = read_new(file, first.checkpoint)
    assert second.restarted
    assert [event.text for event in second.events if isinstance(event, Message)] == ["another first line", "two"]


@pytest.mark.parametrize(
    "saved",
    [
        {},
        {"offset": "3", "carry": asdict(Carry())},
        {"offset": -3, "carry": asdict(Carry())},
        {"offset": 3},
        {"offset": 3, "carry": {**asdict(Carry()), "nope": 1}},
        {"offset": 3, "carry": {"session_id": "s"}},
        {"offset": 3, "carry": {**asdict(Carry()), "inherited": "yes"}},
    ],
)
def test_a_checkpoint_from_elsewhere_is_refused(saved: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="checkpoint"):
        Checkpoint.from_json(saved)


@pytest.mark.parametrize("content", [b"", b"\n\n", b"not json\n", b'[1, 2]\n"text"\n'])
def test_a_file_without_a_session_is_an_error(tmp_path: Path, content: bytes) -> None:
    path: Path = tmp_path / "s.jsonl"
    path.write_bytes(content)
    with pytest.raises(ValueError, match="holds no session"):
        read_session(session_file(path, "claude"))


def test_odd_values_do_not_stop_the_reading() -> None:
    lines: list[bytes] = [
        b'{"type":"assistant","message":null,"timestamp":17}\n',
        b'{"type":"assistant","message":{"content":[null,{"type":"text"}],"usage":{"input_tokens":"9"}}}\n',
        b'\xff\xfe{"broken"\n',
        b'{"deep":' + b"[" * 200_000 + b"]" * 200_000 + b"}\n",
        _claude_user("still here"),
    ]
    events: list[Event] = list(read_events(lines, "claude"))
    assert isinstance(events[-1], Message) and events[-1].text == "still here"


def test_a_time_in_another_unit_does_not_stop_the_reading() -> None:
    update: dict[str, object] = {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "hi"}}
    line: bytes = _line({"timestamp": 1_798_329_600_000, "params": {"sessionId": "s", "update": update}})
    message: Event = list(read_events([line], "grok"))[-1]
    assert isinstance(message, Message) and (message.text, message.at) == ("hi", None)


@pytest.mark.parametrize(
    ("decimals", "expected"), [("", 0), (".5", 500_000), (".12345", 123_450), (".1234567", 123_456)]
)
def test_a_time_is_read_with_any_number_of_decimals(decimals: str, expected: int) -> None:
    line: bytes = _line({"type": "USER_INPUT", "content": "hi", "created_at": f"2026-12-26T08:00:00{decimals}Z"})
    message: Event = next(read_events([line], "antigravity"))
    assert isinstance(message, Message)
    assert message.at == datetime(2026, 12, 26, 8, 0, 0, expected, tzinfo=timezone.utc)


def test_the_command_line_lists_and_adds_up(home: Path) -> None:
    listed: subprocess.CompletedProcess[str] = _command(home, "list", "--tool", "claude", "--days", "99999")
    assert listed.returncode == 0 and len(listed.stdout.splitlines()) == 4
    path: str = str(_root(home, "claude").path)
    report: dict[str, object] = json.loads(_command(home, "usage", path, "--tool", "claude").stdout)
    assert report["subagents"] == 3 and report["tool_calls"] == 1
    assert report["usage_by_model"] == {
        "model-a": asdict(
            Usage(
                input_tokens=800,
                cache_read_tokens=240,
                cache_write_tokens=160,
                cache_write_1h_tokens=120,
                output_tokens=336,
            )
        )
    }
    assert _command(home / "empty", "list").returncode == 1
    assert _command(home, "usage", str(home / "missing.jsonl"), "--tool", "codex").returncode == 1


@pytest.mark.parametrize("tool", ["codex", "grok"])
def test_the_wrong_tool_is_an_error_and_not_a_count_of_nothing(home: Path, tool: Tool) -> None:
    result: subprocess.CompletedProcess[str] = _command(home, "usage", str(_root(home, "claude").path), "--tool", tool)
    assert (result.returncode, result.stdout) == (1, "")
    assert f"reads as a session of {tool}" in result.stderr


def test_a_file_outside_the_tools_folder_can_be_read(home: Path) -> None:
    moved: Path = Path(shutil.copy(find_sessions(["antigravity"], home=home)[0].path, home / "moved.jsonl"))
    assert session_file(moved, "antigravity").session_id == "moved"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no file here that every machine holds")
def test_a_file_near_the_top_of_the_disk_can_be_read() -> None:
    top: SessionFile = session_file(Path("/dev/null"), "antigravity")
    assert (top.session_id, top.parent_id) == ("null", None)


@pytest.mark.parametrize("days", ["0", "-1", "nan", "inf", "1e12"])
def test_impossible_days_are_wrong_arguments(home: Path, days: str) -> None:
    result: subprocess.CompletedProcess[str] = _command(home, "list", f"--days={days}")
    assert result.returncode == 2 and "must be above 0" in result.stderr


def test_a_file_that_cannot_be_opened_is_named_without_a_traceback(home: Path) -> None:
    (home / ".codex/sessions/rollout-odd.jsonl").mkdir()
    result: subprocess.CompletedProcess[str] = _command(home, "list", "--tool", "codex")
    assert result.returncode == 1 and "rollout-odd.jsonl" in result.stderr and "Traceback" not in result.stderr


def _root(home: Path, tool: Tool) -> SessionFile:
    """The session with a subagent, or the only one."""
    files: list[SessionFile] = find_sessions([tool], home=home)
    parents: set[str | None] = {file.parent_id for file in files}
    return next((file for file in files if file.session_id in parents), files[0])


def _is_typed(message: Message) -> bool:
    return message.role == "user" and not message.injected and not message.inherited and bool(message.text.strip())


def _line(value: Mapping[str, object]) -> bytes:
    return json.dumps(value).encode("utf-8") + b"\n"


def _claude_user(text: str, **more: object) -> bytes:
    return _line({"type": "user", "sessionId": "s", "message": {"role": "user", "content": text}, **more})


def _claude_answer(message_id: str, *, output: int) -> bytes:
    usage: dict[str, object] = {"input_tokens": 10, "output_tokens": output}
    message: dict[str, object] = {"id": message_id, "model": "model-a", "content": [], "usage": usage}
    return _line({"type": "assistant", "sessionId": "s", "message": message})


def _codex_total(given: int, output: int, *, last: Sequence[int], cached: int = 0) -> bytes:
    info: dict[str, object] = {
        "total_token_usage": {"input_tokens": given, "cached_input_tokens": cached, "output_tokens": output},
        "last_token_usage": {"input_tokens": last[0], "output_tokens": last[1]},
    }
    return _line({"type": "event_msg", "payload": {"type": "token_count", "info": info}})


def _command(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "uppercut_agent_transcripts", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.pathsep.join(sys.path)},
    )
