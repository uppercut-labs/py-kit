# uppercut-publish-scan

Looks for text that must not leave before you push, publish or deploy: private names, home folders, email addresses, tokens and the values of an env file. One command covers a tree, staged changes, a range of commits, the whole history, a commit message, a built web page and packed archives. Python standard library only.

It fails when it finds something. It also fails when there was nothing to look at, so an empty build folder is never reported as clean.

```sh
pip install uppercut-publish-scan
```

macOS, Linux and Windows, Python 3.10 or later, and git for everything except `--folder` and `--archive`.

## Use

Keep a private word list outside the repository:

```text
# names that stay inside
marrow ?gate
```

```console
$ publish-scan --tree --history --words ../words.txt
data.csv:200001: private-word: line 2 of the word list
logo.bin: private-word: line 2 of the word list
data.csv:200001 (commit ea62ae8752): private-word: line 2 of the word list
notes.md:1 (commit e9bf3dc686): private-word: line 2 of the word list
publish-scan: 4 found (looked at 11 files, 6 commits)
$ echo $?
1
```

The `logo.bin` line is a word inside a binary file. The `notes.md` line was typed while resolving a merge and removed by the next commit. A finding names the line of the word list, never the word, so the output can go in a public log.

Common jobs:

```sh
# Before a release: the tree, the history and the exact file being uploaded
publish-scan --tree --history --archive dist/pack-1.0.0.tgz --words "$LIST" --allow-email press@example.com --gitleaks

# A repository about to be public
publish-scan --history --preset public-tree --words "$LIST"

# A finished web build, before it is deployed
publish-scan --folder dist --preset client-bundle --values-from .env --forbid-file '*.map'

# Commit hooks: pre-commit, then commit-msg
publish-scan --staged --allow-empty --preset secrets --preset home-paths --words "$LIST"
publish-scan --message "$1" --preset attribution --words "$LIST"
```

## What to look at

Give any of these together. With none, it is `--tree .`.

| Option | What it reads |
| --- | --- |
| `--tree [DIR]` | Files git would publish: tracked, or new and not ignored. Outside a git repository, every file |
| `--folder DIR` | Every file in a folder, ignored by git or not |
| `--staged` | Files the next commit adds or changes, as they are staged |
| `--range A..B` | Files, messages and authors of the commits `git rev-list` names. `"HEAD ^origin/main"` works too |
| `--history` | The same for every commit, plus tag messages and branch and tag names. The stash is left out |
| `--message FILE` | One commit message, without git's comment lines |
| `--archive FILE` | `.tgz`, `.whl`, `.tar.gz`, `.nupkg`, `.zip` and other packed files |
| `--file FILE` | One file that is released as it is, such as a script |
| `--repo DIR` | The repository for the four git targets (default: this folder) |

## What to look for

| Option | What it finds |
| --- | --- |
| `--words FILE` | The private word list. `PUBLISH_SCAN_WORDS` can name it instead |
| `--preset NAME` | A ready group: `secrets`, `home-paths`, `emails`, `network`, `attribution`, `public-tree` (all of those) or `client-bundle` |
| `--values-from ENV` | Every value of an env file with 12 characters or more. Shorter ones are listed by name in a note |
| `--public-value NAME` | A name in that env file whose value is no secret |
| `--forbid TEXT` | This exact text. It is printed when found |
| `--forbid-file GLOB` | Files that must not be there |
| `--require GLOB` | A file that must be there. `client-bundle` requires at least one `.js` file |
| `--gitleaks [PATH]` | Also runs [gitleaks](https://github.com/gitleaks/gitleaks), which knows many more tokens, over the trees, folders and commits, and over the files inside archives. It does not read `--staged` or `--message`: a note says so, and with no other rule the scan stops with 2 |

Lines of the word list, all in any case:

| Line | Meaning |
| --- | --- |
| `marrow ?gate` | A regular expression |
| `word:marrow` | A whole word, so not `marrows` |
| `text:a.b` | Exactly this text |
| `allow:marrowgate-public` | An expression for text that is fine although a word is in it |
| `# note` | Skipped |

## What is fine

| Option | Meaning |
| --- | --- |
| `--allow-email ADDRESS` | The address may appear in files. Once one is given, every commit's author and committer must use one of them. `PUBLISH_SCAN_ALLOWED_EMAILS` takes a comma-separated list |
| `--commit-email ADDRESS` | Every commit's author and committer must use one of these addresses or an `--allow-email` one. Files are still searched for it, so a word list that holds it finds it there |
| `--allow FILE` | A file of `<rule or *> <glob>  # reason` lines. Those findings are counted, not reported, and a line that matches nothing is mentioned |
| `--skip GLOB` | Files not to look at. The summary counts them |
| `--allow-empty` | Lets a target with nothing in it pass, for a hook on a commit that only deletes files |

In a glob, `*` matches `/` too, and a glob without a `/` is matched against the file's own name.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Clean |
| 1 | Something was found, or a file could not be opened |
| 2 | The scan could not run, or a target had nothing to look at |

`--json` prints one object with `ok`, `findings` (`rule`, `detail`, `file`, `line`, `commit`), the counts and the notes.

## Rules it keeps

- Nothing is left out in silence. Files of any size are read, and a 7z, a `.br` file, a zip with a password or an archive that is cut short is a finding. A build that keeps `.br` copies beside its files can pass `--skip '*.br'`, and the summary counts them.
- A binary is searched as bytes and as UTF-16. Archives inside archives are opened, with their comments, owner names and link targets. The text chunks of a PNG are unpacked.
- `%2F`, `\u002f`, `&#47;` and `\/` are also read as what they stand for.
- History is read from the objects a push sends, so replace refs do not hide anything. A shallow clone cannot answer for its history and exits 2.
- The word list is refused when it is empty, and it is a finding when it lies in the tree being scanned.
- A private word in a file name is printed as `***`.

## In Python

```python
from pathlib import Path
from uppercut_publish_scan import PRESETS, RuleSet, Scanner, read_words

words, allowed = read_words(Path("../words.txt"))
scanner = Scanner(RuleSet([*PRESETS["secrets"].rules, *words], allowed))
scanner.folder(Path("dist"))
for finding in scanner.report().findings:
    print(finding)
```

## Limits

- Text drawn in a picture, and text inside a compressed stream of a PDF or a font, is not seen.
- In a binary (a file with a zero byte in its first 4 KB), a word under five letters and an email address are only looked for in readable text of ten characters or more, because compressed data holds four letters by chance.
- UTF-16 text inside a binary is found when its letters are Latin. A UTF-16 text file has no such limit.
- Git LFS files are read on disk by `--tree`. In history only their pointers are.
- In `postgres://app:PASSWORD@host`, a placeholder such as `$PASSWORD`, `${PASSWORD}`, `{password}` or `<password>` is not reported. A real password in capitals after a `$` looks the same and is missed.
- The rules work line by line. A name split over two lines is not found.

## Speed

A tree of 12,126 files (123 MB) took 16 seconds of processor time with a list of 224 words. In history, a line that was clean once is not searched again.

## License

MIT
