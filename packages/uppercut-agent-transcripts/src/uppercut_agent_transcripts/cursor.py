"""Cursor: projects/<folder>/agent-transcripts/**/<session>.jsonl. It writes no times and no usage."""

from __future__ import annotations

import re
from collections.abc import Mapping

from ._json import content_text, object_at, objects_at, text_at
from .events import Carry, Event, Message, ToolCall, ToolResult


def read_line(line: Mapping[str, object], carry: Carry) -> tuple[list[Event], Carry]:
    message: Mapping[str, object] = object_at(line, "message")
    is_user: bool = line.get("role") == "user"
    events: list[Event] = []
    if isinstance(message.get("content"), str):
        events.append(_message(str(message["content"]), is_user=is_user))
    for block in objects_at(message, "content"):
        call_id: str = text_at(block, "id") or text_at(block, "tool_use_id") or ""
        if block.get("type") == "text":
            events.append(_message(text_at(block, "text") or "", is_user=is_user))
        elif block.get("type") == "tool_use":
            events.append(ToolCall(None, call_id, text_at(block, "name") or "", block.get("input")))
        elif block.get("type") == "tool_result":
            is_error: bool = block.get("is_error") is True
            events.append(ToolResult(None, call_id, content_text(block.get("content")), is_error=is_error))
    return events, carry


def _message(text: str, *, is_user: bool) -> Message:
    if not is_user:
        return Message(at=None, role="assistant", text=text)
    typed: re.Match[str] | None = re.search(r"<user_query>\s*(.*?)\s*</user_query>", text, re.DOTALL)
    return Message(at=None, role="user", text=typed.group(1) if typed else text)
