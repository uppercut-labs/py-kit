# uppercut-text-replace

Replaces exact text in files. Each old text must occur the expected number of times, once by default. If any edit fails to match, no file is written and the exit status is 1.

It is written for coding agents and scripts that edit files from a shell, where a plain `s.replace(old, new)` that finds nothing changes nothing and reports nothing.

```sh
pip install uppercut-text-replace
```

## Command line

```sh
text-replace notes.md <<'EOF'
<<<<<<< OLD
The build takes ten minutes.
======= NEW
The build takes four minutes.
>>>>>>> END
EOF
```

- Repeat the block for more edits. They run in order, each on the result of the one before.
- `*** FILE other.md` on a line of its own changes the file for the blocks after it.
- `<<<<<<< OLD x3` expects exactly three matches and replaces all of them.
- A `NEW` part with no lines deletes the matched lines, with their line endings. A blank line in it stays a blank line.
- `--dry-run` prints a diff and writes nothing.

The marker lines must be exactly as shown, so conflict markers such as `<<<<<<< HEAD` and a bare `=======` can be part of the text. A marker line in the wrong place is an error. To edit text that holds these exact markers, use `--old` and `--new` or the Python functions.

For one short edit:

```sh
text-replace config.toml --old 'debug = true' --new 'debug = false'
```

Git Bash on Windows rewrites an argument that starts with `/`, such as `--new /usr/bin`. Use a block for that text.

When the text is not found, the message names the closest line:

```text
text-replace: edit 1: app.py: the old text was not found. The closest line is 41: total = price * count. Nothing was written.
```

| Exit status | Meaning |
| --- | --- |
| 0 | Every edit was applied |
| 1 | An edit did not match, or a file could not be read or written |
| 2 | Wrong usage |

## Python

```python
from uppercut_text_replace import Edit, ReplaceError, apply_edits

changed = apply_edits([
    Edit("app.py", "DEBUG = True", "DEBUG = False"),
    Edit("README.md", "v1.2", "v1.3", count=2),
])
```

`plan_edits` returns the bytes before and after without writing. `replace_in` works on bytes in memory. `parse_script` reads the block format.

## What is kept

- Line endings. A line break in the old text matches LF and CRLF, and new lines take the ending of the text they replace.
- Every byte outside the match, including a byte order mark and bytes that are not UTF-8.
- The file's mode and, for a symbolic link, the link.

Runs by the same user take turns, so two at the same time on one file both count. All edits are checked before the first write. Each file is then replaced atomically with [`uppercut-revisioned-file`](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-revisioned-file). A disk error in the middle of a run over several files can leave the earlier files written.

## License

MIT
