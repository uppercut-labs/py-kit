"""Claude Code: projects/<folder>/<session>.jsonl, with subagents in <session>/subagents/."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Final

from ._json import content_text, count_at, moment_at, object_at, objects_at, text_at
from .events import Carry, Event, Message, SessionInfo, SessionTitle, ToolCall, ToolResult, Usage, UsageRecord

INJECTED: Final[tuple[str, ...]] = (
    "<system-reminder>",
    "<local-command",
    "<bash-stdout",
    "<bash-stderr",
    "<task-notification",
    "Caveat:",
    "[Request interrupted",
    "This session is being continued from a previous conversation",
)
TITLE_KEYS: Final[Mapping[str, str]] = {
    "custom-title": "customTitle",
    "ai-title": "aiTitle",
    "agent-name": "agentName",
    "summary": "summary",
}


def read_line(line: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    kind: str = text_at(line, "type") or ""
    if kind in TITLE_KEYS:
        title: str | None = text_at(line, TITLE_KEYS[kind])
        return ([] if title is None else [SessionTitle(title)]), carry
    if kind not in ("user", "assistant"):
        return [], carry
    events: list[Event] = []
    if carry.session_id is None:
        # A subagent's lines carry its own agentId beside the sessionId of the session that started it.
        session_id: str = text_at(line, "sessionId") or ""
        agent_id: str | None = text_at(line, "agentId") if line.get("isSidechain") is True else None
        info: SessionInfo = SessionInfo(session_id=session_id, cwd=text_at(line, "cwd"))
        if agent_id is not None:
            info = SessionInfo(session_id=f"agent-{agent_id}", parent_id=session_id or None, cwd=info.cwd)
        events.append(info)
        carry = replace(carry, session_id=info.session_id)
    message: Mapping[str, object] = object_at(line, "message")
    at: datetime | None = moment_at(line, "timestamp")
    if kind == "user":
        events += _user(message, at, is_meta=line.get("isMeta") is True)
    else:
        events += _assistant(line, message, at)
    return events, carry


def _user(message: Mapping[str, object], at: datetime | None, *, is_meta: bool) -> list[Event]:
    content: object = message.get("content")
    events: list[Event] = [
        ToolResult(
            at=at,
            call_id=text_at(block, "tool_use_id") or "",
            text=content_text(block.get("content")),
            is_error=block.get("is_error") is True,
        )
        for block in objects_at(message, "content")
        if block.get("type") == "tool_result"
    ]
    text: str = _typed_command(content_text(content))
    if text.strip():
        injected: bool = is_meta or text.lstrip().startswith(INJECTED)
        events.append(Message(at=at, role="user", text=text, injected=injected))
    return events


def _typed_command(text: str) -> str:
    """A slash command as the person typed it, instead of the tags it is stored in."""
    name: re.Match[str] | None = re.search(r"<command-name>(.*?)</command-name>", text, re.DOTALL)
    if name is None:
        return text
    args: re.Match[str] | None = re.search(r"<command-args>(.*?)</command-args>", text, re.DOTALL)
    return f"{name.group(1)} {args.group(1) if args else ''}".strip()


def _assistant(line: Mapping[str, object], message: Mapping[str, object], at: datetime | None) -> list[Event]:
    events: list[Event] = []
    if isinstance(message.get("content"), str):
        events.append(Message(at=at, role="assistant", text=str(message["content"])))
    for block in objects_at(message, "content"):
        if block.get("type") == "text":
            events.append(Message(at=at, role="assistant", text=text_at(block, "text") or ""))
        elif block.get("type") == "thinking" and text_at(block, "thinking"):
            events.append(Message(at=at, role="assistant", text=str(block["thinking"]), is_thinking=True))
        elif block.get("type") == "tool_use":
            events.append(
                ToolCall(
                    at=at,
                    call_id=text_at(block, "id") or "",
                    name=text_at(block, "name") or "",
                    arguments=block.get("input"),
                )
            )
    counts: Mapping[str, object] = object_at(message, "usage")
    model: str | None = text_at(message, "model")
    # "<synthetic>" marks words of the tool's own, such as a usage limit notice. No model answered.
    if counts and model is not None and model != "<synthetic>":
        events.append(
            UsageRecord(
                at=at,
                # One response is written once per content block, each time with the same id.
                record_id=text_at(message, "id") or text_at(line, "uuid") or "",
                model=model,
                usage=_usage(counts),
                effort=text_at(line, "effort"),
                service_tier=text_at(counts, "service_tier"),
                turn_id=text_at(line, "promptId"),
            )
        )
    return events


def _usage(counts: Mapping[str, object]) -> Usage:
    return Usage(
        input_tokens=count_at(counts, "input_tokens"),
        cache_read_tokens=count_at(counts, "cache_read_input_tokens"),
        cache_write_tokens=count_at(counts, "cache_creation_input_tokens"),
        cache_write_1h_tokens=count_at(object_at(counts, "cache_creation"), "ephemeral_1h_input_tokens"),
        output_tokens=count_at(counts, "output_tokens"),
        reasoning_tokens=count_at(object_at(counts, "output_tokens_details"), "thinking_tokens"),
    )
