"""STATUS.md rendering."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .status import format_time, normalize_status

__all__ = ["render_markdown"]


def _label(text: str) -> str:
    """Escapes what would end a Markdown link label early."""
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def render_markdown(
    state: Mapping[str, Any],
    *,
    tz: str | None = None,
    link_resolver: Callable[[str], str] | None = None,
) -> str:
    """Renders the status as Markdown, one section per kind of information, always ending with a newline.

    `tz` shows times in that IANA zone. `link_resolver` turns an output link into the link to show, for example
    `lambda link: safe_output_link(link, root, repo_url=url)`; it may raise to refuse a link.
    """
    s = normalize_status(state)
    resolve = link_resolver or (lambda link: link)
    out: list[str] = [f"# {s['title']}", ""]

    header = []
    if s["state"]:
        header.append(f"State: **{s['state']}**")
    if s["phase"]:
        header.append(f"Phase: {s['phase']}")
    header.append(f"Updated: {format_time(s['updated_at'], tz)}")
    out.append(" · ".join(header))
    where = [part for part in (f"Repository: {s['repository']}" if s["repository"] else "", f"Branch: {s['branch']}" if s["branch"] else "") if part]
    if where:
        out.append(" · ".join(where))
    out.append(f"Task ID: {s['task_id']}")
    if s["summary"]:
        out += ["", s["summary"]]

    out += ["", "## Action required", ""]
    if s["action_required"]:
        for a in s["action_required"]:
            line = f"- **{a['need']}**"
            if a["reason"]:
                line += f": {a['reason']}"
            if a["action"]:
                line += f" Smallest action: {a['action']}"
            if a["default"]:
                line += f" Default if no answer: {a['default']}"
            out.append(line)
    else:
        out.append("No action required from you right now.")

    out += ["", "## Current activity", "", s["current_activity"] or "Nothing running."]

    out += ["", "## Milestones", ""]
    for m in s["milestones"] or []:
        out.append(f"- [{m['status'].replace('_', ' ')}] {m['name']}" + (f" ({m['note']})" if m["note"] else ""))
    if not s["milestones"]:
        out.append("None.")

    out += ["", "## Blockers", ""]
    for b in s["blockers"]:
        parts = [b["cause"]]
        for label, key in (("Impact", "impact"), ("Owner", "owner"), ("Recovery", "recovery"), ("Meanwhile", "independent_work")):
            if b[key]:
                parts.append(f"{label}: {b[key]}")
        out.append("- " + " ".join(parts))
    if not s["blockers"]:
        out.append("None.")

    out += ["", "## Warnings", ""]
    for w in s["warnings"]:
        out.append(f"- ({w['label']}) {w['text']}" if w["label"] else f"- {w['text']}")
    if not s["warnings"]:
        out.append("None.")

    out += ["", "## Decisions", ""]
    for d in s["decisions"]:
        meta = "; ".join(part for part in (d["status"], d["reversibility"]) if part)
        line = f"- {format_time(d['time'], tz)}: " if d["time"] else "- "
        line += d["decision"] + (f" ({meta})" if meta else "") + (f". {d['rationale']}" if d["rationale"] else "")
        out.append(line)
    if not s["decisions"]:
        out.append("None.")

    out += ["", "## Outputs", ""]
    for o in s["outputs"]:
        label = _label(o["label"])
        entry = f"[{label}](<{resolve(o['link'])}>)" if o["link"] else label
        out.append(f"- {entry}" + (f": {o['note']}" if o["note"] else ""))
    if not s["outputs"]:
        out.append("None yet.")

    out += ["", "## Next up", ""]
    out += [f"{index}. {step}" for index, step in enumerate(s["next_up"], 1)] or ["Nothing queued."]

    out += ["", "## Activity", ""]
    for a in s["activity"]:
        out.append(f"- {format_time(a['time'], tz)}: {a['event']}" if a["time"] else f"- {a['event']}")
    if not s["activity"]:
        out.append("None.")

    if s["walk_away"]:
        out += ["", "## Walk-away snapshot", ""]
        out += [f"- {label}: {value}" for label, value in s["walk_away"]]
    if s["delivery"]:
        out += ["", "## Delivery and persistence", ""]
        out += [f"- {label}: {value}" for label, value in s["delivery"]]
    return "\n".join(out) + "\n"
