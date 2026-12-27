# uppercut-agent-transcripts

Finds the session files that agent tools leave on disk and reads them into one shape: messages, tool calls and their results, token counts, and which session started which. It covers Claude Code, Codex, Grok Build, Cursor and Antigravity. Standard library only, and it never writes to a session file.

```sh
pip install uppercut-agent-transcripts
```

macOS, Linux and Windows, Python 3.10 or later.

## Use

```python
from pathlib import Path

from uppercut_agent_transcripts import ToolCall, find_sessions, read_session, usage_with_subagents

files = find_sessions(["claude", "codex"], home=Path("tests/home"))
session_file = next(file for file in files if file.tool == "claude" and file.parent_id is None)
session = read_session(session_file)
print(session.title, session.cwd, [event.name for event in session.events if isinstance(event, ToolCall)])
print(session.usage_by_model)
print(usage_with_subagents(session_file, files))
```

```text
hi /work/project ['Task']
{'model-a': Usage(input_tokens=200, cache_read_tokens=60, cache_write_tokens=40, cache_write_1h_tokens=30, output_tokens=84, reasoning_tokens=0)}
{'model-a': Usage(input_tokens=800, cache_read_tokens=240, cache_write_tokens=160, cache_write_1h_tokens=120, output_tokens=336, reasoning_tokens=0)}
```

Leave `home` out to read this computer's own sessions. `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `GROK_HOME` are followed.

From a shell, both commands print JSON:

```sh
agent-transcripts list --tool codex --days 7
agent-transcripts usage ~/.claude/projects/-work-project/SESSION.jsonl --tool claude
```

Exit codes: 0 done, 1 nothing to read or a file with nothing in it that `--tool` writes, 2 wrong arguments.

## Functions

| Function | What it gives |
| --- | --- |
| `find_sessions(tools, home=None, since=None)` | Every `SessionFile`, newest first: `tool`, `path`, `session_id`, `parent_id`, `modified_at` |
| `session_file(path, tool)` | The same for one path |
| `subagents_of(file, among=None)` | The sessions that this one started, and those that they started. `among` is a list from `find_sessions`; without it the folder is searched each time |
| `read_session(file)` | A `Session`: `title`, `cwd`, `started_at`, `ended_at`, `events`, `usage_by_model`, `skipped_lines` |
| `read_new(file, checkpoint=None)` | Only what was added since the last call, with the next `checkpoint`. Save it with `dataclasses.asdict` and bring it back with `Checkpoint.from_json`. `restarted` says that the file was replaced or cut and has been read again from the start |
| `read_events(lines, tool, session_id=None)` | The events on lines of bytes, for a file inside an archive or on another machine |
| `usage_by_model(events)` | Tokens per model, each response counted once |
| `usage_with_subagents(file, among=None)` | The same for a session and everything below it |

An event is a `Message`, a `ToolCall`, a `ToolResult`, a `UsageRecord`, a `SessionInfo` or a `SessionTitle`. A `Message` has `is_thinking`, `injected` (the tool wrote it, not a person: a reminder, a hook, the environment) and `inherited` (copied from the session this one was forked from). A `UsageRecord` has the model, effort, service tier and turn where the file gives them, so one turn can be added up by its `turn_id`.

## How each format is counted

| Tool | Files | What needs care |
| --- | --- | --- |
| Claude Code | `projects/*/*.jsonl`, and `subagents/` beside each | One response is written on several lines with the same id. The last one counts. Subagents have files of their own, in older releases beside the session |
| Codex | `sessions/**/rollout-*.jsonl`, `archived_sessions/` | Cached input is inside `input_tokens`, so it is taken out. Older releases write only a running total and repeat it, so the steps between totals are counted. A forked session starts with a copy of its parent's history |
| Grok Build | `sessions/*/*/updates.jsonl` | A turn's count already includes its subagents, though they also have files of their own. Cached input is inside `inputTokens` here |
| Cursor | `projects/*/agent-transcripts/**/*.jsonl` | No times and no token counts |
| Antigravity | `antigravity*/brain/*/.system_generated/logs/` | No token counts |

Adding up every Grok session therefore counts subagents twice. Leave out the ones with a `parent_id`.

## Limits

- None of these formats is documented by its maker, and they change. Lines that are not understood are passed over, so a new kind of line shows up as something missing, not as an error.
- The Claude Code, Codex and Grok readers were checked against files that Claude Code 2.1.358, Codex 0.180.0 and 0.98.0, and Grok 1.0.116 wrote while they talked to a stand-in API on loopback. The Cursor and Antigravity readers follow the shape of files read elsewhere and were checked only against hand-made ones.
- A `ToolResult` has `is_error` for Claude Code, Grok Build and Cursor. Codex and Antigravity do not write whether a call failed, so there it is always false.
- The end of a fork's copied history is recognised by the thread ids that recent Codex releases write. For a fork made by a release without them, everything after the copy is marked `inherited` too, and its tokens are left out.
- The Cursor editor's own chats, in its `state.vscdb` database, are not read.
- No prices. The token kinds are kept apart so that a price table can be applied to them.

## License

MIT
