# uppercut-style-check

Checks source code against the [Uppercut style guides](https://starter.uppercut-labs.com/style): TypeScript, React + TypeScript, JavaScript, Python, Rust, Kotlin, Swift + SwiftUI, Dart + Flutter, Godot, C and C++. Each finding is one line with the file, the line and the guide's rule number, so a person or a coding agent can fix it and run the check again.

It reports two kinds of result. A **finding** breaks a rule for certain and fails the run. A **place to read** is somewhere a rule needs judgment, and it never fails the run.

```sh
uvx uppercut-style-check            # run it once, without installing
pip install uppercut-style-check    # or add it to a project
```

It needs Python 3.10 or newer, and no compiler, SDK or project install. Files are parsed with [ast-grep](https://ast-grep.github.io/).

## Command line

```sh
uppercut-style-check                        # every source file git knows in this repository
uppercut-style-check src/player.ts scripts  # these files and folders
uppercut-style-check --changed              # only lines changed since the last commit
uppercut-style-check --changed origin/main  # only lines changed since a branch or commit
uppercut-style-check --rule D017 --limit 0  # every finding for one rule
uppercut-style-check --json                 # everything as one JSON object
uppercut-style-check --rules rust           # each Rust rule and how it is checked
```

```text
src/player.ts:12: D017: check for the missing value instead of writing !
src/player.ts:30: D001: write the type of speed

Places to read. The rule needs a person's or an agent's judgment, so these never fail the run:
  src/player.ts:41: D013: confirm a check just above proves this is PlayerId

Checked 14 files against typescript: 2 findings (D001 1, D017 1), 1 places to read, 22 rules left to review (--rules lists them).
```

The exit code is 0 when there are no findings, 1 when there are, and 2 when the check could not run. Output shows 20 lines for each rule and counts the rest. `--limit` changes that.

A file the parser cannot follow is listed, because a check may have missed something there. Vendored folders, build output, and generated or minified files are left out, and the summary counts the generated ones.

## What it decides

| Guide | Rules | Decided here, in full or in part | By another named tool | By review only |
| --- | --- | --- | --- | --- |
| TypeScript | 26 | 21 | 0 | 5 |
| React + TypeScript | 34 | 11 | 6 | 17 |
| JavaScript | 29 | 14 | 2 | 13 |
| Python | 35 | 24 | 0 | 11 |
| Rust | 36 | 17 | 2 | 17 |
| Kotlin | 38 | 19 | 2 | 17 |
| Swift + SwiftUI | 35 | 12 | 1 | 22 |
| Dart + Flutter | 35 | 13 | 4 | 18 |
| Godot | 25 | 13 | 0 | 12 |
| C | 39 | 30 | 2 | 7 |
| C++ | 52 | 39 | 1 | 12 |

`--rules` prints the sentence for every rule, such as `RS006 ... Checked by the style checker for enums declared in the project`. Most rules it decides also have a part that only a reader can judge, so a clean run doesn't mean a review is done.

The check also reads the settings the guides ask for by name: `tsconfig.json` flags, JavaScript type checking, a strict Python type checker, the Rust toolchain, lints and formatter width, the Dart analyzer's strict modes, Godot's warning levels, C and C++ warning flags, and floating Gradle versions.

## Allowing an exception

Write the rule and the reason in a comment, on the line or directly above it:

```ts
// style-allow: D023 the framework loads this file's default export
export default defineConfig({});
```

`style-allow-file:` covers the whole file. An allowance with no reason is a finding, and so is one that no longer allows anything.

## Settings

Settings are optional. Put them in `uppercut-style-check.toml` at the root, or in a `[tool.uppercut-style-check]` table in `pyproject.toml`.

```toml
exclude = ["legacy/*"]                 # globs; * also matches /
guides = ["typescript", "python"]      # default: every guide that has files

[rules-off]                            # each rule with its reason
D024 = "Component files keep the names the design system publishes."

[c]
level = "form"                         # types, form or max, as the C guide defines them
platform = ["ps2/*"]                   # console and native code, where SDK headers and setup allocation belong
abi = { "ps2/audio.c" = ["on_blank"] } # functions whose signatures an SDK fixes
```

Folders named after a console or an operating system count as platform code by default. An unknown setting is an error.

## In CI

Pin the version, so a new release cannot change a build by itself:

```sh
uvx uppercut-style-check@1.0.0 --changed origin/main
```

## Python

```python
from pathlib import Path

from uppercut_style_check import check_path

report = check_path(Path("."), changed_since="origin/main")
for finding in report.findings:
    print(finding.path, finding.line, finding.rule, finding.message)
```

| Name | What it does |
| --- | --- |
| `check_path(root, paths=(), changed_since=None)` | Check a folder with its own settings and return a `Report` |
| `Report` | `findings`, `reviews` (places to read), `unread`, `checked`, `skipped`, `guides` and `is_clean` |
| `Finding` | `path`, `line`, `rule`, `message` and `is_review`; `str()` gives the output line |
| `guide_rules(guide)` | Every `RuleEntry` of a guide: `id`, `title` and `checked_by` |
| `find_settings(root)`, `Settings` | The settings a folder uses |
| `StyleCheckError` | Bad settings, a missing path or git failing |

## Working on it

```sh
uv sync --all-packages
uv run pytest packages/uppercut-style-check
uv run uppercut-style-check --root packages/uppercut-style-check
```

Each language has one module in `src/uppercut_style_check` and one rule table in `rules/`. A folder under `tests/cases/<guide>/` is a small project whose comments mark the lines that must be reported, and every other line must stay clean. Every rule the checker claims needs such a line. `tests/guides` holds the published guides' rule titles and examples: the examples must pass, and the ones marked "Avoid" must fail. After a guide changes, run `python tests/snapshot_guides.py <path to the guides>`.

C rules C001, C003 and C006 come from [`uppercut-c-style`](https://github.com/uppercut-labs/game-kit/tree/main/packages/uppercut-c-style).

## License

MIT
