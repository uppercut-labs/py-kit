"""Antigravity: brain/<conversation>/.system_generated/logs/transcript_full.jsonl. It writes no usage."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime

from ._json import content_text, moment_at, objects_at, text_at
from .events import Carry, Event, Message, ToolCall, ToolResult


def read_line(line: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    at: datetime | None = moment_at(line, "created_at")
    kind: str = text_at(line, "type") or ""
    text: str = content_text(line.get("content"))
    if kind == "USER_INPUT":
        typed: re.Match[str] | None = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.DOTALL)
        return [Message(at=at, role="user", text=typed.group(1) if typed else text)], carry
    if kind == "PLANNER_RESPONSE":
        events: list[Event] = []
        thinking: str | None = text_at(line, "thinking")
        if thinking is not None:
            events.append(Message(at=at, role="assistant", text=thinking, is_thinking=True))
        if text:
            events.append(Message(at=at, role="assistant", text=text))
        for call in objects_at(line, "tool_calls"):
            events.append(ToolCall(at, text_at(call, "id") or "", text_at(call, "name") or "", call.get("args")))
        return events, carry
    if kind == "GENERIC":
        return [ToolResult(at, "", text)], carry
    if kind == "CHECKPOINT" or not text:
        return [], carry
    return [Message(at=at, role="system", text=text)], carry
