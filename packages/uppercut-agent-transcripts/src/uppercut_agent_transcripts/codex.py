"""Codex: sessions/YYYY/MM/DD/rollout-*.jsonl and archived_sessions/rollout-*.jsonl."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Final

from ._json import content_text, count_at, moment_at, object_at, objects_at, text_at
from .events import Carry, Event, Message, SessionInfo, ToolCall, ToolResult, Usage, UsageRecord

INJECTED: Final[tuple[str, ...]] = (
    "<environment_context>",
    "<codex_internal_context",
    "<permissions instructions>",
    "<skills_instructions>",
    "<user_instructions>",
    "<turn_aborted>",
    "# AGENTS.md",
    "<INSTRUCTIONS>",
)
ITEM_TYPES: Final[frozenset[str]] = frozenset(
    {
        "message",
        "reasoning",
        "function_call",
        "function_call_output",
        "custom_tool_call",
        "custom_tool_call_output",
        "local_shell_call",
        "web_search_call",
    }
)


def read_line(line: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    kind: str = text_at(line, "type") or ""
    payload: Mapping[str, object] = object_at(line, "payload")
    at: datetime | None = moment_at(line, "timestamp")
    if not payload and kind in ITEM_TYPES:
        # Files from 2025 hold the items without a wrapper.
        return _item(line, at, carry), carry
    if kind == "session_meta":
        return _session_meta(payload, carry)
    if carry.inherited and text_at(payload, "thread_id") == carry.session_id:
        carry = replace(carry, inherited=False)
    if kind == "turn_context":
        carry = replace(
            carry,
            model=text_at(payload, "model") or carry.model,
            effort=text_at(payload, "effort") or carry.effort,
            turn_id=text_at(payload, "turn_id") or carry.turn_id,
        )
        return [], carry
    if kind == "response_item":
        return _item(payload, at, carry), carry
    if kind == "token_usage_record":
        return _usage_record(payload, at, carry)
    if kind == "event_msg" and payload.get("type") == "token_count":
        return _running_total(payload, at, carry)
    return [], carry


def _session_meta(meta: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    meta_id: str = text_at(meta, "id") or ""
    if carry.session_id is not None and meta_id != carry.session_id:
        # A forked session starts with a copy of its parent: the parent's own meta line, then its history.
        parent: SessionInfo = SessionInfo(session_id=carry.session_id, parent_id=meta_id)
        return [parent], replace(carry, inherited=True)
    spawn: Mapping[str, object] = object_at(object_at(object_at(meta, "source"), "subagent"), "thread_spawn")
    info: SessionInfo = SessionInfo(
        session_id=meta_id,
        parent_id=(
            text_at(meta, "parent_thread_id") or text_at(spawn, "parent_thread_id") or text_at(meta, "forked_from_id")
        ),
        cwd=text_at(meta, "cwd"),
    )
    return [info], replace(carry, session_id=meta_id)


def _item(item: Mapping[str, object], at: datetime | None, carry: Carry) -> list[Event]:
    kind: str = text_at(item, "type") or ""
    call_id: str = text_at(item, "call_id") or text_at(item, "id") or ""
    inherited: bool = carry.inherited
    if kind == "message":
        text: str = content_text(item.get("content"))
        role: str | None = text_at(item, "role")
        if role == "assistant":
            return [Message(at=at, role="assistant", text=text, inherited=inherited)]
        if role == "user":
            injected: bool = text.lstrip().startswith(INJECTED)
            return [Message(at=at, role="user", text=text, injected=injected, inherited=inherited)]
        return []  # The developer role repeats the tool's own instructions in every session.
    if kind == "reasoning":
        summary: str = "\n".join(text_at(part, "text") or "" for part in objects_at(item, "summary"))
        return (
            [Message(at=at, role="assistant", text=summary, is_thinking=True, inherited=inherited)] if summary else []
        )
    if kind in ("function_call", "custom_tool_call"):
        arguments: object = item.get("arguments" if kind == "function_call" else "input")
        return [ToolCall(at, call_id, text_at(item, "name") or "", arguments, inherited=inherited)]
    if kind in ("local_shell_call", "web_search_call"):
        name: str = "shell" if kind == "local_shell_call" else "web_search"
        return [ToolCall(at, call_id, name, item.get("action"), inherited=inherited)]
    if kind in ("function_call_output", "custom_tool_call_output"):
        return [ToolResult(at, call_id, content_text(item.get("output")), inherited=inherited)]
    return []


def _usage_record(payload: Mapping[str, object], at: datetime | None, carry: Carry) -> tuple[list[Event], Carry]:
    carry = replace(carry, has_usage_records=True, counted=carry.counted + 1)
    owner: str | None = text_at(payload, "thread_id")
    if carry.inherited or (owner is not None and carry.session_id is not None and owner != carry.session_id):
        return [], carry  # The parent's file has these.
    record: UsageRecord = UsageRecord(
        at=at,
        record_id=text_at(payload, "response_id") or f"{carry.session_id}:{carry.counted}",
        model=text_at(payload, "model") or carry.model or "unknown",
        usage=_usage(object_at(payload, "usage")),
        effort=text_at(payload, "reasoning_effort") or carry.effort,
        service_tier=text_at(payload, "service_tier"),
        turn_id=text_at(payload, "turn_id") or carry.turn_id,
    )
    return [record], carry


def _running_total(payload: Mapping[str, object], at: datetime | None, carry: Carry) -> tuple[list[Event], Carry]:
    """Older releases write only the session's running total, and write the same one more than once."""
    info: Mapping[str, object] = object_at(payload, "info")
    total: Mapping[str, object] = object_at(info, "total_token_usage")
    if carry.has_usage_records or not total:
        return [], carry
    after: Carry = replace(
        carry,
        total_input=count_at(total, "input_tokens"),
        total_cached=count_at(total, "cached_input_tokens"),
        total_cache_written=count_at(total, "cache_write_input_tokens"),
        total_output=count_at(total, "output_tokens"),
        total_reasoning=count_at(total, "reasoning_output_tokens"),
    )
    if after == carry or carry.inherited:
        return [], after
    after = replace(after, counted=carry.counted + 1)
    counts: Mapping[str, object] = {
        "input_tokens": after.total_input - carry.total_input,
        "cached_input_tokens": after.total_cached - carry.total_cached,
        "cache_write_input_tokens": after.total_cache_written - carry.total_cache_written,
        "output_tokens": after.total_output - carry.total_output,
        "reasoning_output_tokens": after.total_reasoning - carry.total_reasoning,
    }
    if after.total_input < carry.total_input or after.total_output < carry.total_output:
        counts = object_at(info, "last_token_usage")  # The total started again.
    record: UsageRecord = UsageRecord(
        at=at,
        record_id=f"{carry.session_id}:{after.counted}",
        model=carry.model or "unknown",
        usage=_usage(counts),
        effort=carry.effort,
        turn_id=carry.turn_id,
    )
    return [record], after


def _usage(counts: Mapping[str, object]) -> Usage:
    """Codex counts cached and cache-written input inside `input_tokens`."""
    cached: int = count_at(counts, "cached_input_tokens")
    written: int = count_at(counts, "cache_write_input_tokens")
    return Usage(
        input_tokens=max(count_at(counts, "input_tokens") - cached - written, 0),
        cache_read_tokens=cached,
        cache_write_tokens=written,
        output_tokens=count_at(counts, "output_tokens"),
        reasoning_tokens=count_at(counts, "reasoning_output_tokens"),
    )
