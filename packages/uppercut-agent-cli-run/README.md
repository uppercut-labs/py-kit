# uppercut-agent-cli-run

Runs one headless turn of an agent CLI and gives back one result, whichever CLI it was. It covers Claude Code (`claude`), Codex (`codex`), Grok Build, formerly Cursor Agent (`grok`), and Antigravity (`agy`). Every call names its model, its effort and its time limit, and a call without one of them does not start.

```sh
pip install uppercut-agent-cli-run
```

macOS, Linux and Windows, Python 3.10 or later. The CLIs themselves are not included, and it never signs in to one.

## Use

```python
from uppercut_agent_cli_run import run_agent

run = run_agent(
    "codex",
    "List this folder, then say you are done.",
    model="gpt-5.6-luna",
    effort="low",
    timeout_seconds=600,
)
print(run.status, run.ok, repr(run.text))
print(run.usage)
print(run.turns, run.cost_usd, run.denied_actions)
```

```text
finished True 'All done.'
Usage(input_tokens=300, cache_read_tokens=100, cache_write_tokens=0, cache_write_1h_tokens=0, output_tokens=60, reasoning_tokens=20)
1 None ()
```

From a shell, the prompt goes in on stdin and the answer comes out on stdout:

```sh
agent-cli-run claude --model claude-haiku-5-5 --effort low --timeout 600 < prompt.md > answer.md
```

`--json` prints the whole result instead of the answer. Arguments after `--` go to the CLI as they are.

## Options

| Option of `run_agent` | Flag | What it does |
| --- | --- | --- |
| `model`, `effort`, `timeout_seconds` | `--model`, `--effort`, `--timeout` | Always needed |
| `cwd="."` | `--cwd` | The folder the agent works in |
| `access="read"` | `--access` | What the agent may do with nobody there to approve it, see below |
| `schema=None` | `--schema FILE` | A JSON Schema for the answer. The value comes back in `structured`, and a run without one fails |
| `resume=None` | `--resume ID` | Continues the session with this `session_id` |
| `ignore_user_settings=False` | `--ignore-user-settings` | Leaves the user's own settings out. Claude Code and Codex only; the other two refuse the call |
| `env=None` | `--keep-api-keys` | The agent's environment, exactly as given. Left out, it is `agent_environment(cli)` |
| `extra_args=()` | after `--` | More flags for the CLI. One that a named option already answers is refused |
| `stream_path=None` | `--stream-file` | Keeps the CLI's JSON lines, written as they arrive. An existing file is never overwritten |
| `on_event=None` | | Called with each JSON line as it arrives, on another thread |
| `cancel=None` | Ctrl+C, SIGTERM, a closed terminal or Ctrl+Break | A `threading.Event` that stops the run |
| `grace_seconds=15`, `max_output_bytes=100_000_000` | | How long a soft stop may take, and how much output is too much |
| `executable=None`, `wrapper=()` | `--executable` | Another copy of the CLI, and words to put in front of it, such as `("nice", "-n", "10")` |

`read_stream(cli, text, resumed=False)` reads JSON lines that were saved earlier, for runs that something else started.

### Access

| `access` | Claude Code | Codex | Grok Build | Antigravity |
| --- | --- | --- | --- | --- |
| `"read"` | `--permission-mode dontAsk` | `sandbox_mode=read-only`, `approval_policy=never` | `--permission-mode dontAsk` | `--mode plan --sandbox` |
| `"edit"` | `--permission-mode acceptEdits` | `sandbox_mode=workspace-write`, `approval_policy=never` | `--permission-mode acceptEdits` | `--mode accept-edits --sandbox` |
| `"skip-permission-checks"` | `--dangerously-skip-permissions` | `--dangerously-bypass-approvals-and-sandbox` | `--always-approve` | `--dangerously-skip-permissions` |

`"read"` and `"edit"` use each CLI's own checks, and those differ. Only Codex puts every command in a sandbox. Grok counts a bare `touch` or `mkdir` as reading and runs it. Codex's `"edit"` also lets commands write to the system's temporary folders. Rules in the user's settings still apply, in both directions.

Codex refuses to work outside a Git repository. That check stays on; pass `extra_args=["--skip-git-repo-check"]` to turn it off.

## Result

| Field | What it holds |
| --- | --- |
| `status` | `finished`, `failed`, `rate-limited`, `timed-out`, `cancelled`, `output-limit` or `not-started` |
| `ok` | It finished with an answer, at the effort the call named |
| `text`, `earlier_answers` | The final answer, and answers from earlier turns when background work made the agent take another. After a stop, `text` is the last thing it said |
| `structured` | The answer that fits `schema` |
| `error` | Why the run is no use, in one line |
| `denied_actions` | What the CLI refused to run. The run can still finish, so look here when the task had to change something |
| `effort_ignored` | The CLI said that it dropped the effort. `ok` is then false |
| `usage`, `usage_by_model` | Token counts. Fresh, cached and cache-written input never overlap. `None` means the CLI reported nothing |
| `usage_covers` | `run`, `partial-run` (stopped early, so the counts are a floor) or `conversation` (a resumed Codex session reports only the total of all its runs) |
| `cost_usd` | The CLI's own estimate for this run, or `None` when it has none that can be trusted |
| `session_id`, `turns`, `exit_code`, `duration_seconds`, `stderr`, `argv`, `stream_path`, `rate_limit_resets_at` | As named. The prompt is never in `argv` |

A call that is wrong raises `CallRefused` and starts nothing. Everything that happens after the start is a result, not an exception.

Exit codes of `agent-cli-run`: 0 finished, 1 failed or effort dropped, 2 refused, 75 rate limited, 124 timed out, 125 too much output, 127 the CLI is not there, 130 cancelled.

## Rules it keeps

- No permission check of a CLI is skipped or loosened unless the call says `access="skip-permission-checks"` or `"edit"`, or names the flag in `extra_args`.
- Exit code 0 is not success. The CLI must also have written its closing line, with an answer and no error in it.
- An API key in the environment would turn a subscription run into a billed one, so the CLI's own keys and endpoints are removed. `agent_environment(cli, keep_api_keys=True)` or `--keep-api-keys` keeps them.
- Inside a Claude Code session, that session's own variables are not passed on.
- A stop ends everything the run started. These CLIs run each shell command in a session of its own, which a kill of the CLI's process group does not reach. The CLI gets SIGTERM, or Ctrl+Break on Windows, and `grace_seconds` to clean up first, and any command that is still there afterwards is killed, one started during that time included.

## Which flags were checked, and how

| CLI | Checked on December 26, 2026 with | Not checked |
| --- | --- | --- |
| Claude Code | 2.1.358 from npm: `--help`, and every flag used here in real runs against a stand-in API on loopback | `--dangerously-skip-permissions`, which it refuses for root. It is in `--help` |
| Codex | 0.180.0 from npm: the same. 0.162.1 has no `--effort` flag, so the effort goes in as `-c model_reasoning_effort=`, which 0.180.0 takes with a deprecation notice | |
| Grok Build | 1.0.116 from npm: the same, plus the guide it ships | Other release channels. Someone on a build that calls itself `cursor-agent` should run `tests/test_real_clis.py` from the repository first |
| Antigravity | Its online reference and headless guide | Everything: it is not on npm, so no flag here has met the program. `--add-dir` matters because it otherwise works in a scratch folder of its own |

Claude Code and Grok accept a level they do not use and only warn about it. That is why an unknown Claude level is refused before the start, and why `effort_ignored` exists.

## Limits

- The real CLIs were run on Linux. On macOS and Windows the tests use stand-ins for them. On Windows a `.cmd` launcher is refused when an argument holds characters that `cmd.exe` would misread; pass the CLI's `.exe` as `executable`.
- One turn per call. It does not retry, queue or wait out a rate limit.
- Gemini CLI is left out: it has no effort flag, so a call could not name one.
- Prices are not in here. `cost_usd` is only what the CLI said.

## License

MIT
