# uppercut-agent-dashboard

Renders an agent's `status.json` as a `STATUS.md` and an `index.html` page, and checks that a served dashboard is the one expected. The page escapes every value from the status, carries `dashboard-task-id` and `dashboard-updated-at` meta tags, and polls `status.json` so a stale tab reloads itself. The endpoint check proves a local or private-network URL serves the intended task and revision. Standard library only.

## Install

```sh
pip install uppercut-agent-dashboard
```

Requires Python 3.10 or newer. Showing times in another zone (`tz=`) needs the tz database, which Windows does not have; install the `tz` extra there: `pip install "uppercut-agent-dashboard[tz]"`.

## Example

```sh
python -m uppercut_agent_dashboard docs/agent-dashboard/my-task --tz America/Chicago
python -m uppercut_agent_dashboard docs/agent-dashboard/my-task --check
agent-dashboard-endpoint verify --url http://127.0.0.1:4420/ --task-id my-task --updated-at 2026-09-29T19:00:00Z
```

```python
from pathlib import Path
from uppercut_agent_dashboard import render_dir

render_dir(Path("docs/agent-dashboard/my-task"), poll_seconds=15, tz="America/Chicago")
```

## Status shape

`task_id` and `updated_at` are required. Everything else is optional, and several spellings are accepted so older files keep rendering:

| Field | Accepted forms |
| --- | --- |
| `title` | `title` or `task` |
| `action_required` | a list, one object, a string, or null; object fields `need` (or `title`), `reason`, `action` (or `smallest_action`), `default` (or `permitted_default`); `{"needed": false}` means nothing is needed |
| `current_activity` | a string, or an object with `operation` and `checkpoint` |
| `milestones` | entries with `name`, `title` or `label`, and `status` or `state` (`pending`, `in_progress`, `complete`, `blocked`), optional `note` or `detail` |
| `blockers` | `cause`, `impact`, `owner`, `recovery`, `independent_work`; a bare string is a cause |
| `warnings` | `label` and `text` (or `detail`); a bare string is the text |
| `decisions` | `time` or `at`, `decision` or `title`, `status` or `state`, `reversibility` or a boolean `reversible`, `rationale` |
| `outputs` | `label` or `title`, a link in `link`, `href`, `path` or `url`, optional `note` |
| `next_up` | a list of strings |
| `activity` | `activity` or `activity_log`, entries with `time` or `at` and `event` |
| `walk_away` | `walk_away` or `walk_away_snapshot`, an object of `last_good`, `unfinished`, `next_safe_step`, `touched`, `processes`, `input_needed`, `recovery_rule` and their longer aliases |
| `delivery` | `mode` or `surface`, `url`, `last_verified`, `persistence`, `limitations` and their longer aliases |

`normalize_status(state)` returns the single shape the renderers read.

## Functions

| Function | What it does |
| --- | --- |
| `render_dir(directory, *, css, title, poll_seconds=15, tz, project_root, repo_url, branch="main", allow_external_links=False, reload="replace", check=False)` | Reads `status.json`, writes `STATUS.md` and `index.html` beside it atomically and returns both paths. With `check=True` it writes nothing and raises `StatusError` when a view is missing or stale |
| `render_markdown(state, *, tz, link_resolver)` | The Markdown text |
| `render_html(state, *, css, title, poll_seconds=15, tz, link_resolver, reload="replace")` | The HTML page. `poll_seconds=None` makes a static snapshot with no script |
| `polling_script(task_id, updated_at, interval_seconds=15, *, reload="replace")` | The polling script. A `status.json` for another `task_id` is reported on the page and does not reload |
| `safe_output_link(path, root=None, *, repo_url=None, branch="main", allow_external=False)` | Returns the link to show for an output, or raises `LinkError` |
| `esc(value)` | HTML-escapes a value, including quotes |
| `format_time(value, tz)` | An ISO timestamp in an IANA zone, or the value unchanged |
| `atomic_write_text(path, text)`, `load_status(directory)` | File helpers |
| `check_port(port)`, `verify_endpoint(url, task_id, updated_at, timeout=5)`, `CheckError` | Endpoint checks, see below |

### Output links

`safe_output_link` accepts a relative file path inside the project and refuses everything else: empty links, absolute paths, drive letters, any URL scheme including `javascript:` and `file:`, queries and fragments, control characters, and any `..` that leaves the project. Given a `root` it resolves the path on disk, so a symlink pointing outside is refused. With `repo_url` the path becomes `<repo_url>/blob/<branch>/<path>`. `allow_external` lets `http` and `https` URLs through unchanged. `render_dir` checks every link before it writes anything, so a refused link leaves the old files in place.

### Styling

`css` replaces the default stylesheet, so a project keeps its own theme while sharing the structure. `render_html` takes a plain string; the command line takes `--css file`.

## Endpoint check

`agent-dashboard-endpoint` (or `python -m uppercut_agent_dashboard.endpoint`) has two read-only commands.

| Command | What it does |
| --- | --- |
| `port --port N` | Fails when 127.0.0.1:N cannot be bound. It does not reserve the port |
| `verify --url U --task-id T --updated-at S [--timeout 5]` | Fetches `U/status.json` and `U/index.html`, never following redirects and never using proxies, and fails unless both have `T` and `S`, the types are `application/json` and `text/html`, and the page has exactly one of each meta marker |

Exit status is 0 on success and 1 on failure, with the reason on stderr.

## Command line

`python -m uppercut_agent_dashboard <directory>` takes `--css`, `--title`, `--poll SECONDS` (0 for a snapshot), `--tz`, `--project-root`, `--repo-url`, `--branch`, `--allow-external-links`, `--reload {replace,reload}` and `--check`.

## Tests

`pytest` runs the renderers, link validation, escaping, atomic writes, the command line, and the endpoint checks against local servers on loopback ports. No network is needed.

## License

MIT
