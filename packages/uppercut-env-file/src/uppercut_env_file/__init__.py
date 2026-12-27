"""Read named keys from a .env file, with the rule and the error messages of the package's shared cases.

    from uppercut_env_file import find_env_file, require_key

    token = require_key("API_TOKEN", find_env_file("workspace.env", override="WORKSPACE_ENV"))

Standard library only, and one file, so it can also be copied. No error holds a value.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = [
    "EnvFileError",
    "ParsedEnv",
    "find_env_file",
    "key_names",
    "parse_env",
    "require_key",
    "require_keys",
]

SETTING: Final[re.Pattern[str]] = re.compile(r"[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=")
KEY_REQUEST: Final[re.Pattern[str]] = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:=([A-Za-z_][A-Za-z0-9_]*))?")
LINE_END: Final[re.Pattern[str]] = re.compile(r"\r\n|\r|\n")
NOTE: Final[re.Pattern[str]] = re.compile(r"[ \t]#.*", re.DOTALL)
TOKEN: Final[re.Pattern[str]] = re.compile(r"[!-~]+")
BLANKS: Final[str] = " \t\r\n"


class EnvFileError(Exception):
    """Something is wrong with a key or its file. The message has key names and a path in it, never a value."""


@dataclass(frozen=True)
class ParsedEnv:
    """What a .env text holds. For a repeated key the last line counts.

    `values` has every key whose last line can be read (an empty value is an empty string) and is left out of
    `repr`. `malformed` has the keys whose last line has a quote that never closes, or text after the closing
    quote. `repeated` has the keys that are set on more than one line.
    """

    values: Mapping[str, str]
    malformed: tuple[str, ...]
    repeated: tuple[str, ...]

    def __repr__(self) -> str:
        return f"ParsedEnv(keys={tuple(self.values)}, malformed={self.malformed}, repeated={self.repeated})"


@dataclass(frozen=True)
class _KeyRequest:
    wanted: str
    stored: str


def _quoted_value(first: str, quote: str, following: Sequence[str]) -> tuple[str, int] | None:
    """The value and the number of lines it takes, or None when it is malformed."""
    done: str = ""
    rest: str = first
    for used in range(len(following) + 1):
        before, found, after = rest.partition(quote)
        if found:
            note: str = after.strip(" \t")
            return (done + before, used + 1) if not note or note.startswith("#") else None
        if used < len(following):
            done += rest + "\n"
            rest = following[used]
    return None


def _value_and_lines(raw: str, following: Sequence[str]) -> tuple[str, int] | None:
    """The value and the number of lines it takes, or None when it is malformed."""
    text: str = raw.strip(" \t")
    if text[:1] in ("'", '"') and text:
        return _quoted_value(text[1:], text[0], following)
    return NOTE.sub("", raw).strip(" \t"), 1


def parse_env(text: str) -> ParsedEnv:
    """Read .env text that is already in memory. The README has the rule."""
    lines: list[str] = LINE_END.split(text.removeprefix("\ufeff"))
    latest: dict[str, str | None] = {}
    repeated: dict[str, None] = {}
    index: int = 0
    while index < len(lines):
        setting: re.Match[str] | None = SETTING.match(lines[index])
        if setting is None:
            index += 1
            continue
        key: str = setting.group(1)
        if key in latest:
            repeated[key] = None
        parsed: tuple[str, int] | None = _value_and_lines(lines[index][setting.end() :], lines[index + 1 :])
        latest[key] = None if parsed is None else parsed[0]
        index += 1 if parsed is None else parsed[1]
    return ParsedEnv(
        values={key: value for key, value in latest.items() if value is not None},
        malformed=tuple(key for key, value in latest.items() if value is None),
        repeated=tuple(repeated),
    )


def _read_text(file: str | Path) -> str:
    # The caught errors are not chained: a UnicodeDecodeError carries the whole file.
    try:
        data: bytes = Path(file).read_bytes()
    except FileNotFoundError:
        raise EnvFileError(f"{file} does not exist") from None
    except OSError:
        raise EnvFileError(f"{file} cannot be read") from None
    try:
        text: str = data.decode("utf-8")
    except UnicodeDecodeError:
        raise EnvFileError(f"{file} is not UTF-8 text") from None
    if "\0" in text:
        raise EnvFileError(f"{file} is not UTF-8 text")
    return text


def _parse_key_request(name: str) -> _KeyRequest:
    match: re.Match[str] | None = KEY_REQUEST.fullmatch(name)
    if match is None:
        # The name is left out: it may be a value that was passed in the wrong place.
        raise EnvFileError("a key name is letters, digits and underscores, and does not start with a digit")
    return _KeyRequest(wanted=match.group(1), stored=match.group(2) or match.group(1))


def _problem_with(key: str, env: ParsedEnv, token: bool) -> str | None:
    """What stops a key from being used, in the words of the error, or None when nothing does."""
    if key in env.malformed:
        return f"{key} is malformed"
    value: str | None = env.values.get(key)
    if value is None:
        return f"{key} is missing"
    if not value.strip(BLANKS):
        return f"{key} is empty"
    return f"{key} is not a token" if token and TOKEN.fullmatch(value) is None else None


def require_keys(
    names: Iterable[str],
    file: str | Path,
    *,
    environment: Mapping[str, str] | None = None,
    token: bool = False,
) -> dict[str, str]:
    """The value of every named key: from the environment when it is set and not blank there, otherwise from the file.

    `WANTED=STORED` answers under the name WANTED with what the file calls STORED. `environment` is `os.environ`
    unless given; pass `{}` to use the file alone. `token=True` refuses a value that is not one printable ASCII
    word, which an HTTP client would quote in its error. Raises one EnvFileError that names every key that is
    missing, empty or malformed.
    """
    requests: list[_KeyRequest] = [_parse_key_request(name) for name in names]
    if not requests:
        raise EnvFileError("no key names were given")
    variables: Mapping[str, str] = os.environ if environment is None else environment
    found: dict[str, str] = {}
    from_file: list[_KeyRequest] = []
    for request in requests:
        value: str = variables.get(request.wanted, "")
        if not value.strip(BLANKS):
            from_file.append(request)
        elif token and TOKEN.fullmatch(value) is None:
            raise EnvFileError(f"environment: {request.wanted} is not a token")
        else:
            found[request.wanted] = value
    if not from_file:
        return found
    env: ParsedEnv = parse_env(_read_text(file))
    problems: list[str | None] = [_problem_with(request.stored, env, token) for request in from_file]
    if any(problems):
        raise EnvFileError(f"{file}: {', '.join(problem for problem in problems if problem)}")
    for request in from_file:
        found[request.wanted] = env.values[request.stored]
    return found


def require_key(
    name: str,
    file: str | Path,
    *,
    environment: Mapping[str, str] | None = None,
    token: bool = False,
) -> str:
    """The value of one key. See `require_keys`."""
    (value,) = require_keys([name], file, environment=environment, token=token).values()
    return value


def key_names(file: str | Path) -> tuple[str, ...]:
    """The names of the keys in a file, each once, in the order of the file."""
    env: ParsedEnv = parse_env(_read_text(file))
    if env.malformed:
        # After a quote that never closes, the following lines could be part of a value.
        raise EnvFileError(f"{file}: {', '.join(f'{key} is malformed' for key in env.malformed)}")
    if not env.values:
        raise EnvFileError(f"{file} has no keys")
    return tuple(env.values)


def find_env_file(
    name: str,
    *,
    override: str | None = None,
    start: str | Path = ".",
    places: Iterable[str | Path] = (),
    environment: Mapping[str, str] | None = None,
) -> Path:
    """The path of a .env file by its name.

    The variable named by `override` comes first when it is set, then the nearest folder at or above `start` that
    has the file, then `places`. Raises EnvFileError when there is none.
    """
    variables: Mapping[str, str] = os.environ if environment is None else environment
    chosen: str = variables.get(override, "") if override else ""
    if chosen.strip(BLANKS):
        return Path(chosen)
    folder: Path = Path(start).resolve()
    candidates: list[Path] = [parent / name for parent in (folder, *folder.parents)]
    candidates.extend(Path(place) for place in places)
    for path in candidates:
        # A folder is passed over: `.env` is also what some give a Python environment.
        if path.exists() and not path.is_dir():
            return path
    hint: str = f"; set {override} to its path" if override else ""
    raise EnvFileError(f"{name} was not found{hint}")
