# uppercut-run-receipt

Writes one JSON record of a run: a render, a benchmark, a build, a test run. It says which code ran and whether that code was committed, the tool versions, and every input and output with its SHA-256. A checker says later whether the record is still true.

```sh
pip install uppercut-run-receipt
```

macOS, Linux and Windows, Python 3.10 or later, standard library only, and `git` on the path. [`@uppercut-labs/run-receipt`](https://github.com/uppercut-labs/js-kit/tree/main/packages/run-receipt) writes and checks the same receipts in TypeScript, and both pass the same cases.

## Use the command

It works around any program:

```console
$ run-receipt record --run render --out out/receipt.json --input scene.json --output out \
    --tool "ffmpeg=ffmpeg -version" -- python render.py
run-receipt: wrote out/receipt.json, render passed on commit e4b7eb84c9e9, outputs: 1
$ run-receipt verify out/receipt.json --strict --require-clean
true: render passed on commit e4b7eb84c9e9, outputs: 1, inputs not checked: 1
$ echo >> out/film.txt
$ run-receipt verify out/receipt.json
changed      film.txt has changed since the run
NOT TRUE: render passed on commit e4b7eb84c9e9, outputs: 1, inputs not checked: 1
```

`run-receipt record --help` and `run-receipt verify --help` list the options.

| Exit code | `verify` | `record` |
| --- | --- | --- |
| 0 | The files match and the run passed | The command passed |
| 1 | A file is missing, changed or not listed, the run failed, or the code is not what was asked for | The command's own exit code |
| 2 | No readable receipt | No receipt could be written |

An `--output` that is there before the run and that the run leaves alone is still hashed, but `record` says so and names it under `details.notWritten`: a build that was up to date looks the same as one that quietly did nothing. A run that passed and left an `--output` empty gets no receipt.

## Use the library

```python
from pathlib import Path
from uppercut_run_receipt import start_run, verify_receipt

run = start_run(Path("out/receipt.json"), "render", root=Path("."), paths=["game"], inputs=["scene.json"])
# ... render into out/ ...
run.finish(passed=True, outputs=["out"], details={"frames": 240})

problems = verify_receipt(Path("out/receipt.json"), strict=True, require_clean=True).problems
```

| Function | What it does |
| --- | --- |
| `start_run` | Records the code, tools and inputs before the run. `paths` are the parts to judge clean or dirty. Its `finish` hashes the outputs and writes the file |
| `verify_receipt` | Hashes the files again and returns the problems |
| `read_source` | Only the state of the code |
| `parse_receipt` | Decoded JSON as a typed receipt, or a `ReceiptError` that names the field |

## The receipt

`run-receipt.schema.json` in the package is the whole shape. `importlib.resources.files("uppercut_run_receipt")` finds it.

```json
{
  "schema": "run-receipt/1",
  "run": "render",
  "startedAt": "2026-01-02T03:04:05Z",
  "seconds": 12.408,
  "command": ["python", "render.py"],
  "source": { "kind": "clean", "commit": "e4b7eb84c9e9f0d1c2b3a4958677889900aabbcc", "paths": [] },
  "system": { "os": "linux", "arch": "x64" },
  "tools": { "python": "3.13.1", "ffmpeg": "ffmpeg version 7.1" },
  "inputs": [{ "path": "scene.json", "sha256": "2c8b08da...", "bytes": 4 }],
  "outputs": [{ "path": "film.txt", "sha256": "27dd8ed4...", "bytes": 4 }],
  "result": { "passed": true, "details": { "exitCode": 0 } }
}
```

### Clean, dirty or unknown

`source.kind` is one of three words, so a tree that nobody could look at never reads as clean.

| Kind | When | What it holds |
| --- | --- | --- |
| `clean` | Every tracked file is as committed and there are no new files | `commit` |
| `dirty` | A file is changed, staged, deleted or new. Ignored files do not count | `commit`, the `changes` by name, and a `digest` of what is in them |
| `unknown` | Git is missing, failed, or the repository has no commit | The `reason` |

- The state is read before the run, so what the run writes does not make it dirty.
- An edit that `git update-index --assume-unchanged` or `--skip-worktree` hides from `git status` counts as a change. Files that a sparse checkout left out do not.
- `paths` limits the question to parts of the project, and is written down with the answer. Empty means all of it. A path that names nothing is an error, because Git would call it clean.
- Two dirty runs with the same `commit`, `paths` and `digest` ran the same files.
- `digest` is the SHA-256 of one line for each change, in the order of the paths' UTF-8 bytes: the path, a zero byte, what is there now, and a line feed. What is there now is `file:` and the SHA-256 of the content, `link:` and the SHA-256 of where a link points, `gone`, or for a repository inside this one `repository:`, its commit, `:` and either `clean` or its own digest.

## Rules it keeps

- An earlier receipt is removed before the run starts. A run that is stopped leaves none, so an old one cannot pass for it.
- Outputs are named from the receipt's own folder and must be in it, so the folder can move. A path or link that leads out of it is refused.
- Inputs are named from the project. One from outside it keeps only its file name and is marked `outside`.
- The project's path becomes `.` and the home folder `~` in the command, the tool versions and the details. No host or user name is recorded.
- The version of Python is always among the tools. A tool that cannot say its version stops the run before it starts.
- The file is written whole or not at all.

## Limits

- The command is recorded as given. Pass a secret in the environment, never as an argument.
- A receipt is not signed. It shows that files changed by accident, not that nobody rewrote both.
- The library writes down the outputs it is given. It does not know which of them were there before the run; only `record` looks.
- A receipt with no outputs says only that a run passed. `verify` then has no file to look at.
- A file whose own name has a colon or a backslash cannot be an input or an output, because Windows cannot hold it.
- Inside a submodule, an edit hidden with those two marks is not seen.
- A change to a file's permissions makes the tree dirty but does not change the digest.

## License

MIT
