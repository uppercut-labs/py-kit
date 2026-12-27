"""Grok Build: sessions/<folder>/<session>/updates.jsonl."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone

from ._json import content_text, count_at, object_at, objects_at, text_at
from .events import Carry, Event, Message, SessionInfo, ToolCall, ToolResult, Usage, UsageRecord


def read_line(line: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    params: Mapping[str, object] = object_at(line, "params")
    update: Mapping[str, object] = object_at(params, "update")
    at: datetime | None = _moment(count_at(line, "timestamp"))
    events: list[Event] = []
    session_id: str | None = text_at(params, "sessionId")
    if carry.session_id is None and session_id is not None:
        events.append(SessionInfo(session_id=session_id))
        carry = replace(carry, session_id=session_id)
    kind: str = text_at(update, "sessionUpdate") or ""
    if kind == "user_message_chunk":
        text: str = content_text(update.get("content"))
        events.append(Message(at=at, role="user", text=text, injected=text.startswith("<system-reminder>")))
        carry = replace(carry, model=text_at(object_at(update, "_meta"), "modelId") or carry.model)
    elif kind in ("agent_message_chunk", "agent_thought_chunk"):
        is_thinking: bool = kind == "agent_thought_chunk"
        words: str = content_text(update.get("content"))
        events.append(Message(at=at, role="assistant", text=words, is_thinking=is_thinking))
    elif kind == "tool_call":
        call_id: str = text_at(update, "toolCallId") or ""
        events.append(ToolCall(at, call_id, text_at(update, "title") or "", update.get("rawInput")))
    elif kind == "tool_call_update" and update.get("status") in ("completed", "failed"):
        results: list[str] = [content_text(part.get("content")) for part in objects_at(update, "content")]
        output: str | None = text_at(object_at(update, "rawOutput"), "output_for_prompt")
        events.append(
            ToolResult(
                at=at,
                call_id=text_at(update, "toolCallId") or "",
                text=output or "\n".join(results),
                is_error=update.get("status") == "failed",
            )
        )
    elif kind == "turn_completed":
        turn_id: str = text_at(update, "prompt_id") or ""
        by_model: Mapping[str, object] = object_at(object_at(update, "usage"), "modelUsage")
        for model in by_model:
            usage: Usage = _usage(object_at(by_model, model))
            events.append(UsageRecord(at, f"{turn_id}:{model}", model, usage, turn_id=turn_id))
    return events, carry


def _moment(seconds: int) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc) if seconds else None
    except (ValueError, OverflowError, OSError):
        return None  # Not a time in seconds. The rest of the line can still be read.


def _usage(counts: Mapping[str, object]) -> Usage:
    """In this file, unlike in Grok's output, `inputTokens` includes what the cache served and stored."""
    cached: int = count_at(counts, "cachedReadTokens")
    written: int = count_at(counts, "cacheCreationTokens")
    return Usage(
        input_tokens=max(count_at(counts, "inputTokens") - cached - written, 0),
        cache_read_tokens=cached,
        cache_write_tokens=written,
        output_tokens=count_at(counts, "outputTokens"),
        reasoning_tokens=count_at(counts, "reasoningTokens"),
    )
