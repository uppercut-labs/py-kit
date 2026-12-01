"""Read a status.json of any of the shapes agents write and turn it into one normalized shape.

The schema drifted between projects: the action may be a list, an object, a string or null; milestones use
`name`, `title` or `label`; the log is `activity` or `activity_log`; a boolean `reversible` stands in for text.
`normalize_status` accepts all of them so the renderers only ever see one form.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

__all__ = ["StatusError", "format_time", "normalize_status", "STATE_LABELS", "MILESTONE_LABELS"]


class StatusError(ValueError):
    """The status data cannot be rendered."""


STATE_LABELS = {
    "working": "Working",
    "healthy": "Healthy",
    "waiting": "Waiting",
    "attention": "Needs attention",
    "blocked": "Blocked",
    "complete": "Complete",
}

MILESTONE_LABELS = {
    "pending": "Pending",
    "in_progress": "In progress",
    "complete": "Complete",
    "blocked": "Blocked",
}

_WALK_AWAY = (
    ("Last verified good state", ("last_good", "last_verified_good")),
    ("Unfinished", ("unfinished", "unfinished_operation")),
    ("Next safe step", ("next_safe_step",)),
    ("Touched", ("touched",)),
    ("Expected processes", ("processes", "expected_processes")),
    ("Input needed", ("input_needed", "user_action")),
    ("Recovery rule", ("recovery_rule",)),
)

_DELIVERY = (
    ("Mode", ("mode", "surface")),
    ("URL", ("url",)),
    ("Last endpoint check", ("last_verified", "last_verified_at")),
    ("Persistence", ("persistence", "repository_persistence")),
    ("Limitations", ("limitations", "limitation")),
)


def _first(data: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        value = data.get(name)
        if value is not None:
            return value
    return None


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(_text(item) for item in value if item not in (None, ""))
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _items(value: Any) -> list[Any]:
    """A list from a list, a single object or string, or nothing."""
    if value is None or value is False or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _record(item: Any, text_key: str, fields: tuple[tuple[str, tuple[str, ...]], ...]) -> dict[str, str]:
    """Normalizes one list entry: a bare string becomes `{text_key: string}`; an object is read through alias names."""
    if not isinstance(item, Mapping):
        item = {text_key: item}
    return {key: _text(_first(item, *aliases)) for key, aliases in fields}


def _pairs(data: Any, spec: tuple[tuple[str, tuple[str, ...]], ...]) -> list[tuple[str, str]]:
    if not isinstance(data, Mapping):
        return []
    pairs = []
    for label, aliases in spec:
        value = _text(_first(data, *aliases))
        if value:
            pairs.append((label, value))
    return pairs


def _status_key(value: Any) -> str:
    return _text(value).strip().lower().replace(" ", "_").replace("-", "_")


def normalize_status(state: Mapping[str, Any]) -> dict[str, Any]:
    """Returns the status in the one shape the renderers use. Raises StatusError without a `task_id` and `updated_at`."""
    if not isinstance(state, Mapping):
        raise StatusError("status must be a JSON object")
    task_id = _text(state.get("task_id")).strip()
    updated_at = _text(state.get("updated_at")).strip()
    if not task_id:
        raise StatusError("status needs a non-empty task_id")
    if not updated_at:
        raise StatusError("status needs a non-empty updated_at")

    actions = []
    for item in _items(state.get("action_required")):
        if isinstance(item, Mapping) and item.get("needed") is False:
            continue
        actions.append(
            _record(
                item,
                "need",
                (
                    ("need", ("need", "title", "summary")),
                    ("reason", ("reason",)),
                    ("action", ("action", "smallest_action")),
                    ("default", ("default", "permitted_default", "authorized_default")),
                ),
            )
        )

    current = state.get("current_activity")
    if isinstance(current, Mapping):
        activity_text = _text(_first(current, "operation", "text", "summary"))
        checkpoint = _text(current.get("checkpoint"))
        if checkpoint:
            activity_text = f"{activity_text} Next checkpoint: {checkpoint}".strip()
    else:
        activity_text = _text(current)

    milestones = []
    for item in _items(state.get("milestones")):
        entry = _record(
            item,
            "name",
            (
                ("name", ("name", "title", "label")),
                ("status", ("status", "state")),
                ("note", ("note", "detail")),
            ),
        )
        entry["status"] = _status_key(entry["status"]) or "pending"
        milestones.append(entry)

    decisions = []
    for item in _items(state.get("decisions")):
        entry = _record(
            item,
            "decision",
            (
                ("time", ("time", "at")),
                ("decision", ("decision", "title")),
                ("status", ("status", "state")),
                ("reversibility", ("reversibility", "reversible")),
                ("rationale", ("rationale",)),
            ),
        )
        if isinstance(item, Mapping) and isinstance(item.get("reversible"), bool) and not item.get("reversibility"):
            entry["reversibility"] = "reversible" if item["reversible"] else "not reversible"
        decisions.append(entry)

    return {
        "task_id": task_id,
        "updated_at": updated_at,
        "title": _text(_first(state, "title", "task")) or task_id,
        "state": _status_key(state.get("state")),
        "phase": _text(state.get("phase")),
        "repository": _text(state.get("repository")),
        "branch": _text(state.get("branch")),
        "summary": _text(state.get("summary")),
        "action_required": actions,
        "current_activity": activity_text,
        "milestones": milestones,
        "blockers": [
            _record(
                item,
                "cause",
                (
                    ("cause", ("cause", "title")),
                    ("impact", ("impact",)),
                    ("owner", ("owner",)),
                    ("recovery", ("recovery",)),
                    ("independent_work", ("independent_work",)),
                ),
            )
            for item in _items(state.get("blockers"))
        ],
        "warnings": [
            _record(item, "text", (("label", ("label", "title")), ("text", ("text", "detail"))))
            for item in _items(state.get("warnings"))
        ],
        "decisions": decisions,
        "outputs": [
            _record(item, "label", (("label", ("label", "title", "name")), ("link", ("link", "href", "path", "url")), ("note", ("note", "detail"))))
            for item in _items(state.get("outputs"))
        ],
        "next_up": [_text(item) for item in _items(state.get("next_up"))],
        "activity": [
            _record(item, "event", (("time", ("time", "at")), ("event", ("event",))))
            for item in _items(_first(state, "activity", "activity_log"))
        ],
        "walk_away": _pairs(_first(state, "walk_away", "walk_away_snapshot"), _WALK_AWAY),
        "delivery": _pairs(state.get("delivery"), _DELIVERY),
    }


def format_time(value: str, tz: str | None = None) -> str:
    """Shows an ISO timestamp in the named IANA zone, for example `America/Chicago`. Without `tz`, or when the value does not
    parse, it comes back unchanged. The zone needs the tz database: on Windows install the `tzdata` package."""
    if not tz or not value:
        return value
    try:
        from zoneinfo import ZoneInfo

        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            return value
        return moment.astimezone(ZoneInfo(tz)).strftime("%b %d, %I:%M %p %Z")
    except (ValueError, KeyError, ImportError, OSError):
        return value
