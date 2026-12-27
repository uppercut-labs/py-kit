# uppercut-committed-tree-gate

Runs a repository's checks on a commit in a clean checkout of it, not on what happens to be on disk. Use it by hand, or as a pre-push hook that stops a push when the pushed commit fails. A file you forgot to add, or a fix you forgot to commit, then shows up before the push and not after.

```sh
pip install uppercut-committed-tree-gate
```

The command is `tree-gate`. macOS, Linux and Windows, Python 3.10 or later, and git 2.31 or later.

## Use

Commit a `gate.toml` at the top of the repository:

```toml
protect = ["main", "release/*"]
share = ["node_modules"]

[[step]]
name = "tests"
run = "python3 -m unittest -q"

[[step]]
name = "web build"
run = "npm run build"
if_exists = "package.json"
if_changed = ["web", "package.json", "package-lock.json"]
timeout_seconds = 600
```

Turn the hook on once in each clone, then push as usual. Here `clock.py` was never added:

```console
$ tree-gate install
installed /work/tide-clock/.git/hooks/pre-push
$ git push origin main
tree-gate: main 1d721f91fd8b: running 1 of 2 steps in a clean checkout
  note  your folder has changes that are not in this commit; they are not part of the check
  skip  web build: the commit has no package.json
  FAIL  tests (0.1s): status 1
        [...]
        ModuleNotFoundError: No module named 'clock'
        [...]
PUSH REFUSED: 1d721f91fd8b did not pass, and main is protected
error: failed to push some refs to '../remote.git'
```

## Commands

| Command | What it does |
| --- | --- |
| `tree-gate run [REV]` | Checks one commit (default `HEAD`). `--base REV` leaves out steps whose `if_changed` files are the same as there. `--fresh` runs again although it passed before |
| `tree-gate install` | Writes the pre-push hook. It covers all worktrees of the clone, and it never replaces a hook it did not write |
| `tree-gate uninstall` | Removes the hook it wrote |
| `tree-gate status` | Says whether the hook is there, and exits 1 when it is not |
| `tree-gate pre-push` | What the hook runs. Call it with `"$@"` from a hook of your own to combine them |

## gate.toml

| Key | Meaning |
| --- | --- |
| `protect` | Branches, by their name on the remote, where a failure stops the push. Elsewhere it only warns. Left out, every branch is protected. Tags always are |
| `share` | Folders linked in from your working copy, such as `node_modules`, so a check needs no install |
| `[[step]]` | One check. They run in order, and the first failure ends the run |
| `name`, `run` | What to call it, and the command. There is no shell: for a pipe or a variable, write `sh -c '...'` |
| `if_exists` | Only when the commit has this file or folder |
| `if_changed` | Only when one of these changed since what the remote has. For a new branch, since it left the main one. Git's `:!path` leaves a path out |
| `timeout_seconds` | Default 3600. A step that runs over is stopped with everything it started |

A step can read `TREE_GATE_COMMIT` and `TREE_GATE_BASE` (empty when there is nothing to compare with).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Passed, or the push may go ahead |
| 1 | A check failed, or the push is refused |
| 2 | The checks could not run |

## Rules it keeps

- The steps come from the commit's own `gate.toml`. A commit without one cannot be checked, and pushing it is refused.
- When no step ran because nothing they need exists, that is a failure and not a pass.
- The checkout is a new repository that borrows the first one's objects and has its remote branches and tags. A step can read history and use git, and what it commits or configures stays in the checkout.
- Files marked `export-ignore` are there, unlike in a `git archive`.
- A commit that passed is remembered and not checked again. A failure is not remembered.
- The checkout is removed at the end, and a running step is stopped, also after Ctrl-C, a plain `kill` or a closed terminal.
- When `tree-gate` is not on `PATH`, the hook refuses the push.

## Limits

- On Windows a step has to start with a program. Write `sh tools/check`, not `./tools/check`.
- A folder in `share` is the working copy's own. If it is out of date, so is the check, and a step that writes to it changes yours.
- A Python project installed with `pip install -e` is imported from your folder, not from the checkout. Run such tests with the checkout on the path, for example `pythonpath` in the pytest settings.
- On macOS and Linux a step that ends by itself may leave a program running that took a process group of its own, as `setsid` does. Everything else it left is stopped.
- Submodules are not checked out. The run says so.
- `git push --no-verify` skips every hook, this one too.

## License

MIT
