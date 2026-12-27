# uppercut-public-tree-export

Builds the public copy of a private repository from one commit. A list says which files are public and which are internal, and a file in neither list stops the export. The copy is scanned with `publish-scan`, gets one clean commit under the name you give, and is moved into place only when everything passed. It pushes nothing.

```sh
pip install uppercut-public-tree-export
```

macOS, Linux and Windows, Python 3.10 or later, and git. It installs [`uppercut-publish-scan`](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-publish-scan) with it.

## Use

Commit a `public-tree.toml` at the top of the private repository:

```toml
public = ["src/", "LICENSE"]
internal = ["README.md", "notes/", "tools/"]
overlay = "release/public"

[commit]
name = "Sam Example"
email = "sam@example.com"
message = "Tide clock 1.0.0"

[scan]
words = "../words.txt"
```

```console
$ public-tree-export --out ../tide-clock
3 public files from 556271130563, 5 left out
  left out: README.md
  left out: notes/ (2)
  left out: public-tree.toml
  left out: tools/
  from the overlay: README.md
public commit a6b0a7d8a2f1
ready in ../tide-clock; nothing was pushed
```

After someone adds `NEXT.md` without placing it:

```console
$ public-tree-export --out ../tide-clock-2
  NEXT.md is in neither list; add it to public or internal
public-tree-export: not ready, nothing was written
$ echo $?
1
```

For the next release, add one commit to the history that is already public:

```sh
public-tree-export --out ../tide-clock-next --onto ../tide-clock --message "Tide clock 1.1.0"
git -C ../tide-clock pull --ff-only ../tide-clock-next main
```

## Options

| Option | Meaning |
| --- | --- |
| `--out DIR` | A new or empty folder outside the repository |
| `--check` | Go through everything and keep nothing. Give this or `--out` |
| `--repo DIR` | The private repository (default: this folder) |
| `--commit REV` | The commit to export (default `HEAD`) |
| `--config FILE` | Read the settings from disk, to try them before committing. Without it, they are read from the commit |
| `--onto DIR` | A clone of the public repository. The copy becomes one more commit on its `main` |
| `--words FILE` | The private word list, in place of the one in the settings |
| `--message TEXT` | The commit message, in place of the one in the settings |
| `--receipt FILE` | Write the source commit, the public commit and every file on both sides as JSON. It names internal files, so keep it private |

## Settings

| Key | Meaning |
| --- | --- |
| `public`, `internal` | Paths from the top of the repository. A folder ends in `/`, and `*` matches anything, `/` included |
| `overlay` | A folder of the commit whose files go on top of the copy, for a public README or a licence. It needs no place in the lists |
| `[[replace]]` | `find` (a regular expression), `with`, and `files` (a pattern, default `*`). Changes UTF-8 text only |
| `checks` | Commands to run in a copy of the public tree, such as `"python3 scripts/validate.py"`. One that fails stops the export |
| `[commit]` | `name`, `email` and `message`. Leave the table out for a plain folder without git |
| `[scan]` | `presets` (default `["public-tree"]`), `words`, `values_from`, `public_values`, `allow_emails`, `allow` and `gitleaks`, as in `publish-scan`. Files are looked up from the top of the repository |

When several entries match a file, the one with the longest fixed start decides: `src/private/` beats `src/`. A pattern beats the folder it starts in, so `tools/*.sh` beats `tools/`. A tie stays internal.

An internal pattern that starts with `*` is therefore the weakest entry: with `public = ["src/"]` and `internal = ["*.env"]`, `src/prod.env` is public. The export prints a note when that happens. Write `src/*.env` to keep it in.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The copy is ready |
| 1 | It may not go out yet: a file is in neither list, a scan or a check found something, or nothing changed since the last public commit |
| 2 | The export could not run |

After 1 or 2 there is nothing at `--out`, also when the receipt could not be written.

## Rules it keeps

- It reads the commit, never the working folder.
- Files keep their exact bytes and their executable bit. `git add` is not used, because it leaves out what a `.gitignore` names and changes line endings.
- The commit has your source commit's time in UTC, so it shows no time zone, and the same source gives the same public commit.
- Git settings, templates, hooks and signing keys of the machine are not used.
- Links, submodules and Git LFS pointers are refused, since their content is not in the commit.
- The settings file itself stays internal, and so does a `public-tree.toml` in the commit when `--config` names another file.
- With `--onto`, a commit of the clone's `main` that its remote does not have stops the export, because it would go out unseen. It compares with what the clone last fetched. A clone with no remote has its whole history scanned.
- Without a word list it stops. Write `words = false` if you have none.

## Limits

- On Windows a check in `checks` has to start with a program. Write `sh tools/check.sh`, not `./tools/check.sh`.
- It does not check that links between the public files still work, or that no public text names a file that was left out. A project that needs that can run it through `checks`.
- `--onto` works on the branch `main` only, and copies nothing else of the clone: no tags, no other branches.

## License

MIT
