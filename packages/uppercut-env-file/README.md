# uppercut-env-file

Reads named keys from a `.env` file by one written rule. An error names every key that is missing, empty or malformed, and never holds a value.

```sh
pip install uppercut-env-file
```

macOS, Linux and Windows, Python 3.9 or later, standard library only. The same rule for TypeScript is in [`@uppercut-labs/env-file`](https://github.com/uppercut-labs/js-kit/tree/main/packages/env-file), and both pass the same cases.

## Use

Take this file as `keys.env`:

```sh
# services
export MAIL_KEY = "mail-111"   # the live one
MAP_KEY=map-222
STORED_KEY='stored-333'
MAP_KEY=map-444
PHOTO_KEY=
```

```python
from uppercut_env_file import find_env_file, require_key, require_keys

mail_key: str = require_key("MAIL_KEY", "keys.env", token=True)
keys: dict[str, str] = require_keys(["MAP_KEY", "WANTED_KEY=STORED_KEY"], "keys.env")
# {"MAP_KEY": "map-444", "WANTED_KEY": "stored-333"}

require_keys(["PHOTO_KEY", "OTHER_KEY"], "keys.env")
# EnvFileError: keys.env: PHOTO_KEY is empty, OTHER_KEY is missing
```

## Functions

| Function | What it does |
| --- | --- |
| `require_key(name, file, ...)` | One value |
| `require_keys(names, file, ...)` | Several, by name |
| `key_names(file)` | The names in the file, each once. Refused when a line is malformed, because the lines after it could be part of a value |
| `find_env_file(name, ...)` | The path of the file: the variable named by `override` when it is set, then the nearest folder at or above `start`, then each of `places`. A folder of that name, such as a Python environment called `.env`, is passed over |
| `parse_env(text)` | Text that is already in memory. Gives `values`, `malformed` and `repeated` |
| `EnvFileError` | Every error above |

| Lookup option | Default | What it does |
| --- | --- | --- |
| `environment` | `os.environ` | Where to look first. `{}` uses the file alone |
| `token` | `False` | Refuse a value that is not one word of printable ASCII. `http.client` puts a bad header value in its error message, so use it for a value that goes into a header |

## The rule

| Line | Answer |
| --- | --- |
| `A=one two` | `one two`. Spaces and tabs around the value are dropped, nothing else is |
| `export A = one` | `one` |
| `A=pa#ss` | `pa#ss`. A `#` starts a note only after a space or tab |
| `A=one # note` | `one` |
| `A=" one # two "  # note` | <code>&nbsp;one # two&nbsp;</code>, as written between the quotes |
| `A='it "is"'` | `it "is"` |
| `A="C:\new"` | `C:\new`. A backslash is an ordinary character in both kinds of quotes |
| `A=$HOME` | `$HOME`. Nothing is expanded or run |
| `A="first` then `last"` | Two lines. A quoted value goes on until its quote closes |
| `A="one"two`, or a quote that never closes | `A is malformed`. Other keys can still be read |
| `A=` or `A=" "` | `A is empty` |
| `A=old`, later `A=new` | `new`. The last line counts, also when it is empty or malformed |

- A key is letters, digits and underscores and does not start with a digit. Any other line is skipped.
- The file is UTF-8. A byte order mark at the start is skipped, and lines end with LF, CRLF or CR. Anything else, such as the UTF-16 that Windows PowerShell's `>` writes, is refused.
- A lookup takes a key from the environment when it is set and not blank there, and from the file otherwise. The file is not opened when the environment has every key.
- `WANTED=STORED` looks for `WANTED` in the environment and `STORED` in the file, and answers as `WANTED`. It is for a program that wants another name than the one the file uses.
- One error names every key that is missing, empty or malformed.
- A lookup with no names is an error. A name that is not a key name is refused without repeating it, because it may be a value in the wrong place.

## Limits

- It reads. It does not write or change a `.env` file.
- It has no default file. The caller names it, or gives `find_env_file` a name and an override variable.

## License

MIT
