# uppercut-tool-events

The progress lines a command-line tool prints for the app that runs it: a writer for the tool and a reader for the app. Python standard library only.

An app that drives a renderer, a recorder or a background job needs to know that it started, how far it is, and how it ended. Written by hand per app, the two sides drift: one reader stops at a blank line that another skips, and most never notice a tool that says `result` and exits with 1. Here the rule is written down once.

This is the Python half. The TypeScript half, [`@uppercut-labs/tool-events`](https://github.com/uppercut-labs/js-kit/tree/main/packages/tool-events), reads and writes the same lines, starts and stops a tool from Node or Electron, and has the `tool-events check` command, which runs any program and says whether it keeps the rule. Both pass the same cases.

```sh
pip install uppercut-tool-events
```

macOS, Linux and Windows, Python 3.10 or later.

## Write from a tool

```python
import sys
from uppercut_tool_events import EventWriter

events = EventWriter("sample-events", tool="sample", tool_version="1.0.0")
events.stage("working")
events.progress(0.5, {"frame": 120})
events.result({"bytes": 21})
sys.exit(0)
```

```text
{"type":"hello","seq":0,"t_ms":0,"schema":"sample-events","schema_version":"1.0","tool":"sample","tool_version":"1.0.0","pid":4242}
{"type":"stage","seq":1,"t_ms":0,"stage":"working"}
{"type":"progress","seq":2,"t_ms":14,"fraction":0.5,"frame":120}
{"type":"result","seq":3,"t_ms":31,"bytes":21}
```

| `EventWriter` | What it writes |
| --- | --- |
| `EventWriter(schema, *, tool, tool_version, schema_version="1.0", contract=None, pid=None)` | `hello`, as soon as it is made |
| `stage(name, fields)`, `progress(fraction, fields)` | Where the job is. `fraction` is 0 to 1, or `None` while the total is not known |
| `warning(code, message, details)` | Something to know that does not end the job |
| `emit(type, fields)` | An event type of your own |
| `result(fields)`, `error(code, message, details)`, `cancelled(reason, fields)` | The last line |

It numbers the events, keeps `t_ms` from going back, writes a number that JSON or a double cannot hold as `null`, and raises `ValueError` for a call that would break the rule. Two things it does not check: a fraction that goes back, and values nested more than 64 deep. Any thread may call it.

Every call returns `False` once the app has gone. Stop and clean up then, as if stdin had closed. The exit code stays your own.

## Read in an app

```python
import subprocess
from uppercut_tool_events import EventReader, Failed, Fault, Finished, exit_code_fits

reader = EventReader("sample-events")
with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as tool:
    for line in tool.stdout:
        event = reader.feed(line)  # a ToolEvent, a Fault, or None for a blank line
end = reader.end()                 # Finished, Failed, Cancelled or Fault
print(end, exit_code_fits(end, tool.returncode))
```

`read_events(lines, schema)` reads a whole recording at once and returns the events and the ending. `schema=None` takes any name. A `Fault` names what broke: `TOOL_PROTOCOL`, `TOOL_INCOMPATIBLE`, or `TOOL_CRASHED` when the lines stopped without an ending.

## The rule

1. **Two calls.** `--capabilities` prints one JSON object and exits 0, even when a helper program is missing. `--events 1 --stdin-control ...` runs one job and prints its events. The 1 is the major of this rule.
2. **Lines.** stdout holds events and nothing else: UTF-8, one JSON object per line, `\n` after each, no blank lines, no line over 1 MiB, no number past what a double holds, and nothing nested more than 64 deep.
3. **Every event** has `type`, `seq` (from 0, by one) and `t_ms` (whole milliseconds since the start, from a clock that never goes back).
4. **`hello` is first**, before the arguments are checked: `schema`, `schema_version` (`1.x`), `tool`, `tool_version`, and `contract` and `pid` if the tool wants.
5. **One ending is last**: `result`, `error` or `cancelled`. Nothing follows it.
6. **The named types.** `stage` has a `stage`. `progress` may have a `fraction` from 0 to 1 that never goes back, `null` while the total is not known. `warning` and `error` have a `code` in capitals, a `message` for a developer, and a `details` object. `cancelled` has a `reason`: `stdin_closed`, `command` or `signal`.
7. **Exit codes.** 0 after `result`, 1 to 125 after `error` (1 unless there is a reason), 130 after `cancelled`, or 129 or 143 for SIGHUP or SIGTERM.
8. **Cancelling.** The end of stdin, or a line that is `cancel`, stops the job within 2 seconds and leaves nothing half made.
9. **Growing.** Fields and event types of the tool's own are welcome, and so are new ones within a major. A reader ignores what it does not know.
10. **Paths** the caller gave are never repeated; inputs go by their position.

A reader forgives more than a tool may do. It skips blank lines, reads `\r\n`, takes an error without a message, and does not mind a `t_ms` or a `fraction` that goes back. The first ending stands, whatever is printed after it and whatever the exit code.

## Another form it reads

Some tools print lines with `"api_version":"1"`, no `hello` and no `seq`, `percent` from 0 to 100, the error in an `error` object with a small-letter code, and a cancel as the error `cancelled`. Read them with `format="api-version"`, and they come out as the events above.

## Limits

- It starts no process, and the two seconds of a cancel are the tool's own business.
- To split a recording, use `split("\n")` or an open file, not `splitlines()`, which also splits at characters JSON allows inside text.
- Half a character written as `\ud800`, as an odd file name can be, is read and written as U+FFFD.
- A field that is there twice counts by its last value.

## License

MIT
