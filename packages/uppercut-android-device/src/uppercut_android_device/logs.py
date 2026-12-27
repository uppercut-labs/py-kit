"""The lines one app wrote to Android's log, whichever process of it wrote them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

# `logcat -v threadtime -v uid`: date, time, user id, process, thread, level, tag and message.
LINE: Final[re.Pattern[str]] = re.compile(
    r"^(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(\S+?):?\s+(\d+)\s+(\d+)\s+([VDIWEF])\s+(.*?)\s*: ?(.*)$"
)
CRASH: Final[re.Pattern[str]] = re.compile(r"^(?:FATAL EXCEPTION|Fatal signal)")


@dataclass(frozen=True)
class LogLine:
    """One line of the log. `time` is the phone's own clock, without a year."""

    time: str
    user_id: str
    process: int
    level: str
    tag: str
    message: str

    def __str__(self) -> str:
        return f"{self.time} {self.process} {self.level} {self.tag}: {self.message}"


def parse_log(text: str) -> tuple[LogLine, ...]:
    """Every line that is one. Headings such as `--------- beginning of main` are left out."""
    lines: list[LogLine] = []
    for line in text.splitlines():
        match: re.Match[str] | None = LINE.match(line)
        if match is not None:
            lines.append(LogLine(match[1], match[2], int(match[3]), match[5], match[6], match[7]))
    return tuple(lines)


def of_app(lines: tuple[LogLine, ...], user_id: str) -> tuple[LogLine, ...]:
    """The app's own lines. Its user id stays the same when it crashes and starts again."""
    return tuple(line for line in lines if line.user_id == user_id)


def crashes(lines: tuple[LogLine, ...], user_id: str, package: str) -> tuple[LogLine, ...]:
    """Where the app crashed, and where Android says that it stopped responding."""
    silent: re.Pattern[str] = re.compile(rf"^ANR in {re.escape(package)}(?![\w.])")
    return tuple(
        line
        for line in lines
        if (line.user_id == user_id and CRASH.match(line.message))
        or (line.tag == "ActivityManager" and silent.match(line.message))
    )
