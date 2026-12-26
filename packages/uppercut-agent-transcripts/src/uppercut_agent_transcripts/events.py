"""What a session file says, one event at a time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypeAlias

Tool: TypeAlias = Literal["claude", "codex", "grok", "cursor", "antigravity"]


@dataclass(frozen=True)
class Usage:
    """Token counts. The three input counts never overlap, whichever way the tool writes them."""

    input_tokens: int = 0
    """Input that was neither read from the cache nor written to it."""
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    """All cache writes, the one-hour ones included."""
    cache_write_1h_tokens: int = 0
    output_tokens: int = 0
    """All output, reasoning included."""
    reasoning_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cache_write_1h_tokens=self.cache_write_1h_tokens + other.cache_write_1h_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )


@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    parent_id: str | None = None
    """The session that started this one, for a subagent or a fork."""
    cwd: str | None = None


@dataclass(frozen=True)
class SessionTitle:
    title: str


@dataclass(frozen=True)
class Message:
    at: datetime | None
    role: Literal["user", "assistant", "system"]
    text: str
    is_thinking: bool = False
    injected: bool = False
    """A user message that the tool wrote itself: a reminder, the environment, a hook's output."""
    inherited: bool = False
    """Copied from the session this one was forked from."""


@dataclass(frozen=True)
class ToolCall:
    at: datetime | None
    call_id: str
    name: str
    arguments: object
    """As the tool wrote them: an object, or a string when that is what the model sent."""
    inherited: bool = False


@dataclass(frozen=True)
class ToolResult:
    at: datetime | None
    call_id: str
    text: str
    is_error: bool = False
    inherited: bool = False


@dataclass(frozen=True)
class UsageRecord:
    """The tokens of one model response, or of one turn where the tool writes no finer count.

    The same `record_id` can come more than once. The last one counts; `usage_by_model` sees to that.
    """

    at: datetime | None
    record_id: str
    model: str
    usage: Usage
    effort: str | None = None
    service_tier: str | None = None
    turn_id: str | None = None


Event: TypeAlias = SessionInfo | SessionTitle | Message | ToolCall | ToolResult | UsageRecord


@dataclass(frozen=True)
class Carry:
    """What reading a file further needs to know from the lines before. Plain values, so it can be saved as JSON."""

    session_id: str | None = None
    model: str | None = None
    effort: str | None = None
    turn_id: str | None = None
    inherited: bool = False
    has_usage_records: bool = False
    total_input: int = 0
    total_cached: int = 0
    total_cache_written: int = 0
    total_output: int = 0
    total_reasoning: int = 0
    counted: int = 0
