"""What a call may ask for and what a run gives back."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, TypeAlias

CliName: TypeAlias = Literal["claude", "codex", "grok", "agy"]
"""Claude Code, Codex, Grok Build (formerly Cursor Agent) and Antigravity, by the name of their command."""

Access: TypeAlias = Literal["read", "edit", "skip-permission-checks"]
"""What the agent may do without anyone to ask. Only the last one turns a CLI's own checks off."""

RunStatus: TypeAlias = Literal[
    "finished",
    "failed",
    "rate-limited",
    "timed-out",
    "cancelled",
    "output-limit",
    "not-started",
]


class CallRefused(ValueError):
    """The call itself is wrong, so nothing was started."""


@dataclass(frozen=True)
class Usage:
    """Token counts. The three input counts never overlap, whichever way the CLI reports them."""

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


UsageCover: TypeAlias = Literal["run", "partial-run", "conversation"]
"""What the token counts cover: this run, a run stopped before it reported (so they are a floor),
or every run of the resumed conversation because the CLI reports no smaller figure."""


@dataclass(frozen=True)
class StreamReading:
    """What a CLI's JSON output says, before anything is known about the process that wrote it."""

    text: str = ""
    earlier_answers: tuple[str, ...] = ()
    structured: object | None = None
    completed: bool = False
    """The CLI wrote its closing line."""
    error: str | None = None
    rate_limited: bool = False
    rate_limit_resets_at: datetime | None = None
    usage_by_model: Mapping[str, Usage] = field(default_factory=dict)
    usage_covers: UsageCover | None = None
    """None when the CLI reported no usage at all, which is not the same as none used."""
    cost_usd: float | None = None
    turns: int | None = None
    session_id: str | None = None
    denied_actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentRun:
    """One finished, failed or stopped run."""

    cli: CliName
    model: str
    effort: str
    status: RunStatus
    text: str
    """The final answer. After a stopped run, the last thing the agent said."""
    earlier_answers: tuple[str, ...]
    """Answers from earlier turns of the same run, when background work made the agent take another turn."""
    structured: object | None
    """The answer that fits `schema`, or None."""
    error: str | None
    """Why the run is not usable, in one line."""
    effort_ignored: bool
    """The CLI said it dropped the effort that the call named."""
    denied_actions: tuple[str, ...]
    """Actions the CLI refused to run for want of permission. The run can still finish."""
    usage_by_model: Mapping[str, Usage]
    usage_covers: UsageCover | None
    cost_usd: float | None
    """The CLI's own estimate for this run, or None when it gives none that can be trusted."""
    turns: int | None
    session_id: str | None
    rate_limit_resets_at: datetime | None
    exit_code: int | None
    duration_seconds: float
    stderr: str
    argv: tuple[str, ...]
    """The command as it ran. The prompt is never in it."""
    stream_path: Path | None

    @property
    def ok(self) -> bool:
        """The run finished with an answer, at the effort the call named."""
        return self.status == "finished" and not self.effort_ignored

    @property
    def usage(self) -> Usage | None:
        """The counts of every model added up, or None when the CLI reported none."""
        if self.usage_covers is None:
            return None
        return sum(self.usage_by_model.values(), Usage())
