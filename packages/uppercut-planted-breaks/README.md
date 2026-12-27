# uppercut-planted-breaks

Proves that a check can fail. You list breaks by hand, each with the words the check should say. For each one it makes the break in a scratch copy of the project, runs the check, and passes only if the check failed with those words. A second command finds test files that a check never runs.

It works for a check in any language, because the check is just a command. Your own files are never changed, so there is nothing to restore: uncommitted work is safe, and so is stopping it halfway.

```sh
pip install uppercut-planted-breaks
```

macOS, Linux and Windows, Python 3.10 or later. The project's own checks need whatever they need.

## Use

Say `limit.sh` prints a number and `check.sh` must refuse one over 10. Put this in `planted-breaks.toml`:

```toml
check = ["sh", "check.sh"]

[[break]]
name = "the limit is raised"
expect = "FAIL limit"
[[break.edit]]
file = "limit.sh"
old = "LIMIT=10"
new = "LIMIT=11"

[[break]]
name = "the limit is lowered to nothing"
expect = "FAIL limit"
[[break.edit]]
file = "limit.sh"
old = "LIMIT=10"
new = "LIMIT=0"
```

```console
$ planted-breaks run
caught       the limit is raised: FAIL limit: 11 is over 10
survived     the limit is lowered to nothing: sh check.sh passed with the break in place
1 caught, 1 not proven, 0 skipped
```

The second break shows that the check has a hole: nothing notices a limit of 0.

| Command | What it does |
| --- | --- |
| `planted-breaks run [LIST]` | Runs every break. `--only NAME` picks one, `--jobs N` runs several at once, `--json FILE` writes the outcomes, `--memory-mb MB` sets the memory limit on macOS and Linux |
| `planted-breaks check [LIST]` | Only tests that every break still applies. It runs no check, so it is quick enough for every commit |
| `planted-breaks unrun -- COMMAND` | Lists test files that the command never runs |

### The list

TOML, or JSON with the same keys. Keys in the first table can stand at the top for every break, and again in a break to replace them there.

| Key | What it says |
| --- | --- |
| `check` | The command, as a list. It must pass before anything is broken |
| `setup` | Commands to run first, such as a build. If one fails with the break in place, the break is not judged |
| `env` | Extra environment variables, as a table |
| `timeout` | Seconds for each command. 600 unless given |

| Key, top only | What it says |
| --- | --- |
| `root` | Where paths and commands start, relative to the list. The list's own folder unless given |
| `link` | Ignored folders to link into the copy, such as `node_modules`. The check must not write in them |
| `copy` | Ignored files and folders to copy in, such as a build cache or `.env` |

| Key, in a `[[break]]` | What it says |
| --- | --- |
| `name` | What is broken, in plain words |
| `expect` | A regular expression the failing check's output must match |
| `on` | The systems it is for: `linux`, `macos`, `windows`. All of them unless given |
| `[[break.edit]]` | `file` with `old` and `new`, or with `create = "text"`, or with `delete = true`. `old` must be there exactly once, or add `every = true` |

### Test files that nothing runs

```console
$ planted-breaks unrun --except "tests/*.mjs=needs a phone" -- sh check.sh
unrun    other/test_b.py
unrun    sh/test_d.sh
exempt   tests/three.test.mjs (needs a phone)
4 run, 2 unrun, 0 ignored by: sh check.sh
```

It does not guess from the command. In a scratch copy it replaces every test file with one that only fails and says its number, runs the command, puts back the files whose number it saw, and goes on until the command passes. The files that still hold a certain failure then are run by nothing. A file that failed while the command still passed is listed as `ignored`: something throws the exit code away.

It knows JavaScript, TypeScript, Python and shell files called `*.test.*`, `*.spec.*`, `test-*`, `test_*.py`, `*_test.py`, `*.test.sh` and `test_*.sh`. `--tests GLOB` names others, `--link` and `--copy` work as in a list, and `--root DIR` is the project.

## Verdicts

| Verdict | Meaning |
| --- | --- |
| `caught` | The check failed and said the expected words |
| `survived` | The check passed with the break in place |
| `wrong reason` | It failed and never said the words |
| `vague` | It says the words when it passes too, so they prove nothing |
| `stale` | The text to replace is gone or is there more than once |
| `not judged` | A setup step failed, or the check ran out of time or memory |
| `skipped` | The break is for another system |

| Exit code | Meaning |
| --- | --- |
| 0 | Every break was caught, or every test file is run |
| 1 | At least one was not |
| 2 | It cannot judge: a bad list, a check that fails before anything is broken, no break for this system, no test files |
| 130 | Stopped by Ctrl+C, a kill or a closed terminal, or by Ctrl+Break on Windows. The running check and the copies are gone first |

## Rules it keeps

- Each break gets a fresh copy of the repository as it is now: committed, staged, unstaged and new files, without the ignored ones.
- The copy has its own `.git` with the same commits, branches, tags and index, so checks that use Git work. It has no remote, so nothing in it can push. Variables that a Git hook sets are not passed on, because they would lead back to the real repository.
- Everything a check starts is stopped when it ends, also a browser or server that put itself in a process group of its own. On macOS and Linux a check that uses more than half of the machine's memory is stopped, because a break can make code allocate for ever.
- An edit that would reach a file outside the copy, through a link or `..`, is refused. So is a test file that `unrun` would have to replace there. Test files in a linked folder are left out.

## Limits

- On macOS and Linux a program that leaves the check's process group is found while the check runs, twice a second. One that leaves in the check's last half second, and that nothing in the check started any more by then, can stay.
- A linked folder can lead back to the real project: a workspace package in `node_modules`, or a Python project installed as editable. The check then reads the unbroken code and the break shows as `survived`. Put that folder under `copy`, or install it again in `setup`.
- On Windows there is no memory limit and no `--memory-mb`.
- `kill -9` leaves a `planted-breaks-*` folder in the temporary folder. The project is still untouched.
- `unrun` runs the command several times, once for each step of the command that stops at a failure.
- A check that writes to a fixed path outside its project still does.

## License

MIT
