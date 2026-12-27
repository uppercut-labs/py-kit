"""The files a skill's Markdown points at."""

from __future__ import annotations

import re
from typing import Final
from urllib.parse import unquote

_FENCE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)", re.DOTALL | re.MULTILINE)
_CODE: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")
_TITLE: Final[str] = r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?"
_TARGET: Final[str] = r"(?:<([^<>\n]+)>|([^()\s<>]+(?:\([^()\s]*\)[^()\s<>]*)?))"
_LINK: Final[re.Pattern[str]] = re.compile(rf"(?<!\\)\]\(\s*{_TARGET}{_TITLE}\s*\)")
_DEFINITION: Final[re.Pattern[str]] = re.compile(rf"^ {{0,3}}\[[^\]\n^][^\]\n]*\]:[ \t]*{_TARGET}{_TITLE}[ \t]*$", re.MULTILINE)
"""The line `[name]: path` that a link such as `[text][name]` takes its target from."""
_ELSEWHERE: Final[re.Pattern[str]] = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|/|#|\$)", re.IGNORECASE)
_NAMED: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w./~$}-])((?:scripts|references|assets|agents)/[\w./-]*\w\.[A-Za-z0-9]{1,5})(?![\w/*<{-])"
)
"""A file named from the skill's own folder: `scripts/check.py`. A `<name>` or `*` in it makes it an example."""


def linked_paths(markdown: str) -> tuple[str, ...]:
    """The relative targets of Markdown links, without `#part` and `?query`. Code is not read for links."""
    prose: str = _CODE.sub("", _FENCE.sub("", markdown))
    found: list[tuple[str, str]] = [*_LINK.findall(prose), *_DEFINITION.findall(prose)]
    written: list[str] = [bracketed or plain for bracketed, plain in found]
    targets: list[str] = [unquote(re.sub(r"[?#].*$", "", target)) for target in written if not _ELSEWHERE.match(target)]
    return tuple(dict.fromkeys(target for target in targets if target))


def named_paths(markdown: str) -> tuple[str, ...]:
    """Files of the skill that the text names in code marks, such as `scripts/check.py`."""
    found: list[str] = [path for code in _CODE.findall(_FENCE.sub("", markdown)) for path in _NAMED.findall(code)]
    return tuple(dict.fromkeys(found))
