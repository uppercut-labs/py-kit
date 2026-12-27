"""Reading each CLI's JSON lines into one shape."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Final

from ._json import count_at, number_at, object_at, object_on_line, objects_at, text_at
from .result import CliName, StreamReading, Usage, UsageCover

UNNAMED_MODEL: Final[str] = "unknown"
"""The key in `usage_by_model` when a CLI reports counts without saying which model used them."""

RATE_LIMIT_TEXT: Final[re.Pattern[str]] = re.compile(
    r"usage limit|rate.?limit|limit reached|too many requests|\b429\b", re.IGNORECASE
)


def read_stream(cli: CliName, text: str, *, resumed: bool = False) -> StreamReading:
    """Reads the JSON lines that `cli` printed. Lines that are cut short or are not JSON are skipped.

    `resumed` says that the run continued an earlier conversation. It matters because Claude Code and Codex then
    report totals for the whole conversation.
    """
    events: list[Mapping[str, object]] = []
    # Not splitlines(): it also ends a line at characters such as U+2028, which an answer may hold as they are.
    for line in text.split("\n"):
        event: Mapping[str, object] | None = object_on_line(line)
        if event is not None:
            events.append(event)
    return _READERS[cli](events, resumed)


def _claude(events: Sequence[Mapping[str, object]], resumed: bool) -> StreamReading:
    return _messages(events, resumed, reports_cost=True)


def _grok(events: Sequence[Mapping[str, object]], resumed: bool) -> StreamReading:
    # This format always writes a cost and writes 0 for one it does not know.
    return _messages(events, resumed, reports_cost=False)


def _messages(events: Sequence[Mapping[str, object]], resumed: bool, *, reports_cost: bool) -> StreamReading:
    """Claude Code's stream-json, which Grok's streaming-messages-json also writes."""
    results: list[Mapping[str, object]] = [event for event in events if event.get("type") == "result"]
    last: Mapping[str, object] = results[-1] if results else {}
    session_id: str | None = None
    said: str = ""
    seen: dict[str, tuple[str, Usage]] = {}
    denied: list[str] = []
    resets_at: datetime | None = None
    limit_hit: bool = False
    for event in events:
        session_id = text_at(event, "session_id") or session_id
        kind: object = event.get("type")
        if kind == "assistant":
            message: Mapping[str, object] = object_at(event, "message")
            message_id: str | None = text_at(message, "id")
            model: str = text_at(message, "model") or UNNAMED_MODEL
            if model == "<synthetic>":
                continue  # The CLI's own words for a failure, not the agent's.
            if message_id is not None:
                # One response is written once per content block, each time with the same id.
                seen[message_id] = (model, _message_usage(object_at(message, "usage")))
            if event.get("parent_tool_use_id") is None:
                said = _joined_text(message) or said
        elif kind == "system" and event.get("subtype") == "permission_denied":
            denied.append(text_at(event, "tool_name") or "unknown tool")
        elif kind == "rate_limit_event":
            info: Mapping[str, object] = object_at(event, "rate_limit_info")
            if info.get("status") == "rejected":
                limit_hit = True
                resets_at = _moment(number_at(info, "resetsAt")) or resets_at
    if last.get("permission_denials"):
        denied = [text_at(entry, "tool_name") or "unknown tool" for entry in objects_at(last, "permission_denials")]

    error: str | None = None
    if last.get("is_error") is True:
        error = _error_text(last) or text_at(last, "subtype") or "the run ended with an error"
    if error is not None:
        limit_hit = limit_hit or last.get("api_error_status") == 429 or RATE_LIMIT_TEXT.search(error) is not None
        found: re.Match[str] | None = re.search(r"\|(\d{10})\b", error)
        if resets_at is None and found is not None:
            resets_at = _moment(float(found.group(1)))
    usage, covers, cost = _messages_usage(results, seen, resumed)
    answer: object = last.get("result")
    return StreamReading(
        text=answer if isinstance(answer, str) and error is None else said,
        earlier_answers=tuple(text for text in (text_at(result, "result") for result in results[:-1]) if text),
        structured=last.get("structured_output"),
        completed=bool(results),
        error=error,
        rate_limited=error is not None and limit_hit,
        rate_limit_resets_at=resets_at,
        usage_by_model=usage,
        usage_covers=covers,
        cost_usd=cost if reports_cost else (cost or None),
        turns=sum(count_at(result, "num_turns") for result in results) if results else None,
        session_id=session_id,
        denied_actions=tuple(denied),
    )


def _messages_usage(
    results: Sequence[Mapping[str, object]],
    seen: Mapping[str, tuple[str, Usage]],
    resumed: bool,
) -> tuple[Mapping[str, Usage], UsageCover | None, float | None]:
    """Counts per model, what they cover, and the cost.

    `modelUsage` counts subagents, which `usage` leaves out, but in a resumed conversation it starts from the earlier
    runs' total. `model_usage_since_last_result` has neither problem and is missing from older releases.
    """
    if not results:
        if not seen:
            return {}, None, None
        partial: dict[str, Usage] = {}
        for model, usage in seen.values():
            partial[model] = partial.get(model, Usage()) + usage
        return partial, "partial-run", None
    last: Mapping[str, object] = results[-1]
    if all(isinstance(result.get("model_usage_since_last_result"), dict) for result in results):
        by_model: dict[str, Usage] = {}
        costs: list[float | None] = []
        for result in results:
            table: Mapping[str, object] = object_at(result, "model_usage_since_last_result")
            for model in table:
                by_model[model] = by_model.get(model, Usage()) + _model_usage(object_at(table, model))
                costs.append(_model_cost(object_at(table, model)))
        return by_model, "run", _total(costs)
    totals: Mapping[str, object] = object_at(last, "modelUsage")
    if totals and not resumed:
        listed: list[float | None] = [_model_cost(object_at(totals, model)) for model in totals]
        return (
            {model: _model_usage(object_at(totals, model)) for model in totals},
            "run",
            _total(listed),
        )
    main_loop: Usage = sum((_message_usage(object_at(result, "usage")) for result in results), Usage())
    names: list[str] = [model for model, _ in seen.values()]
    cost: float | None = None if resumed else number_at(last, "total_cost_usd")
    return {names[-1] if names else UNNAMED_MODEL: main_loop}, "run", cost


def _message_usage(usage: Mapping[str, object]) -> Usage:
    return Usage(
        input_tokens=count_at(usage, "input_tokens"),
        cache_read_tokens=count_at(usage, "cache_read_input_tokens"),
        cache_write_tokens=count_at(usage, "cache_creation_input_tokens"),
        cache_write_1h_tokens=count_at(object_at(usage, "cache_creation"), "ephemeral_1h_input_tokens"),
        output_tokens=count_at(usage, "output_tokens"),
        reasoning_tokens=count_at(object_at(usage, "output_tokens_details"), "thinking_tokens"),
    )


def _model_usage(usage: Mapping[str, object]) -> Usage:
    return Usage(
        input_tokens=count_at(usage, "inputTokens"),
        cache_read_tokens=count_at(usage, "cacheReadInputTokens"),
        cache_write_tokens=count_at(usage, "cacheCreationInputTokens"),
        cache_write_1h_tokens=count_at(usage, "cacheCreationEphemeral1hInputTokens"),
        output_tokens=count_at(usage, "outputTokens"),
        reasoning_tokens=count_at(usage, "thinkingTokens"),
    )


def _model_cost(usage: Mapping[str, object]) -> float | None:
    """The CLI's estimate for one model. For a model newer than its price table it writes a wrong one and says so."""
    return None if usage.get("costBasis") == "unknown" else number_at(usage, "costUSD")


def _total(costs: Iterable[float | None]) -> float | None:
    """The sum, or None when any part of it is unknown."""
    total: float = 0.0
    for cost in costs:
        if cost is None:
            return None
        total += cost
    return total


def _codex(events: Sequence[Mapping[str, object]], resumed: bool) -> StreamReading:
    said: str = ""
    session_id: str | None = None
    usage: Usage | None = None
    turns: int = 0
    completed: bool = False
    error: str | None = None
    denied: list[str] = []
    for event in events:
        kind: object = event.get("type")
        if kind == "thread.started":
            session_id = text_at(event, "thread_id")
        elif kind == "item.completed":
            # An item of type "error" is a notice: the turn goes on after it.
            item: Mapping[str, object] = object_at(event, "item")
            if item.get("type") == "agent_message":
                said = text_at(item, "text") or said
            elif item.get("type") == "command_execution" and _is_sandbox_denial(item):
                denied.append(text_at(item, "command") or "command")
        elif kind == "turn.completed":
            turns += 1
            completed, error = True, None
            usage = _codex_usage(object_at(event, "usage"))
        elif kind == "turn.failed":
            completed = True
            error = text_at(object_at(event, "error"), "message") or "the turn failed"
        elif kind == "error":
            # "Reconnecting... 2/5" is one of these too, so only an error that no turn.completed follows counts.
            error = text_at(event, "message") or "the CLI reported an error"
    covers: UsageCover | None = None
    if usage is not None:
        covers = "conversation" if resumed else "run"
    return StreamReading(
        text=said,
        structured=_json_or_none(said),
        completed=completed,
        error=error,
        rate_limited=error is not None and RATE_LIMIT_TEXT.search(error) is not None,
        usage_by_model={} if usage is None else {UNNAMED_MODEL: usage},
        usage_covers=covers,
        turns=turns if completed else None,
        session_id=session_id,
        denied_actions=tuple(denied),
    )


def _is_sandbox_denial(item: Mapping[str, object]) -> bool:
    return item.get("status") in ("failed", "declined") and "denied by sandbox" in (
        text_at(item, "aggregated_output") or ""
    )


def _codex_usage(usage: Mapping[str, object]) -> Usage:
    """Codex counts cached and cache-written input inside `input_tokens`."""
    cached: int = count_at(usage, "cached_input_tokens")
    written: int = count_at(usage, "cache_write_input_tokens")
    return Usage(
        input_tokens=max(count_at(usage, "input_tokens") - cached - written, 0),
        cache_read_tokens=cached,
        cache_write_tokens=written,
        output_tokens=count_at(usage, "output_tokens"),
        reasoning_tokens=count_at(usage, "reasoning_output_tokens"),
    )


def _agy(events: Sequence[Mapping[str, object]], resumed: bool) -> StreamReading:
    said: str = ""
    session_id: str | None = None
    result: Mapping[str, object] = {}
    for event in events:
        session_id = text_at(event, "conversation_id") or session_id
        if event.get("event") == "step_update":
            step: Mapping[str, object] = object_at(event, "step_update")
            if step.get("step_type") == "agent_response":
                said += text_at(step, "text_delta") or ""
        elif event.get("event") == "result":
            result = object_at(event, "result")
        elif "status" in event and "response" in event:
            # The single object that --output-format json prints.
            result = event
    status: str | None = text_at(result, "status")
    error: str | None = None
    if status is not None and status != "SUCCESS":
        error = text_at(result, "error") or f"the run ended with status {status}"
    counts: Mapping[str, object] = object_at(result, "usage")
    model: str = text_at(result, "model") or UNNAMED_MODEL
    return StreamReading(
        text=text_at(result, "response") or said,
        structured=result.get("structured_output"),
        completed=status is not None,
        error=error,
        rate_limited=error is not None and RATE_LIMIT_TEXT.search(error) is not None,
        usage_by_model={model: _agy_usage(counts)} if counts else {},
        usage_covers="run" if counts else None,
        turns=count_at(result, "num_turns") if result else None,
        session_id=text_at(result, "conversation_id") or session_id,
        denied_actions=_agy_denied(result.get("denied_actions")),
    )


def _agy_usage(usage: Mapping[str, object]) -> Usage:
    """Cache reads are counted beside `input_tokens` here, and its `total_tokens` leaves them out."""
    return Usage(
        input_tokens=count_at(usage, "input_tokens"),
        cache_read_tokens=count_at(usage, "cache_read_tokens"),
        output_tokens=count_at(usage, "output_tokens"),
        reasoning_tokens=count_at(usage, "thinking_tokens"),
    )


def _agy_denied(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(entry if isinstance(entry, str) else json.dumps(entry) for entry in value)


def _joined_text(message: Mapping[str, object]) -> str:
    parts: list[str | None] = [
        text_at(block, "text") for block in objects_at(message, "content") if block.get("type") == "text"
    ]
    return "".join(part for part in parts if part)


def _error_text(result: Mapping[str, object]) -> str | None:
    errors: object = result.get("errors")
    if isinstance(errors, list) and errors:
        return "; ".join(str(entry) for entry in errors)
    return text_at(result, "result")


def _json_or_none(text: str) -> object | None:
    try:
        value: object = json.loads(text)
    except ValueError:
        return None
    return value


def _moment(seconds: float | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=timezone.utc)


_READERS: Final[Mapping[CliName, Callable[[Sequence[Mapping[str, object]], bool], StreamReading]]] = {
    "claude": _claude,
    "codex": _codex,
    "grok": _grok,
    "agy": _agy,
}
