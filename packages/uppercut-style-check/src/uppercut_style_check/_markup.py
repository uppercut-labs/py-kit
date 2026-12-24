"""CSS and HTML: the text-and-icons rule reaches generated content and markup too."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from ._emoji import emoji_lines
from ._model import Check, Hit, Source
from ._project import Project

_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/|<!--.*?-->", re.DOTALL)
_TYPESCRIPT: Final[tuple[str, ...]] = (".ts", ".tsx", ".mts", ".cts")


def check_emoji(source: Source, project: Project) -> Iterator[Hit]:
    """D026 or JS029: no emoji in styles or markup, whichever guide the project follows."""
    if source.is_test:
        return
    rule: str = "D026" if any(other.suffix in _TYPESCRIPT for other in project.sources) else "JS029"
    visible: str = _COMMENT.sub(lambda comment: re.sub(r"[^\n]", " ", comment[0]), source.text)
    for line in emoji_lines(visible):
        yield Hit(rule, line + 1, "use text or an icon from the project's set instead of an emoji")


CHECKS: Final[tuple[Check, ...]] = (check_emoji,)
