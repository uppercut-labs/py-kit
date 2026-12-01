"""index.html rendering: escaped HTML with the identity meta tags and a polling script."""

from __future__ import annotations

import html
import json
from collections.abc import Callable, Mapping
from typing import Any

from .status import MILESTONE_LABELS, STATE_LABELS, format_time, normalize_status

__all__ = ["DEFAULT_CSS", "esc", "polling_script", "render_html"]


def esc(value: Any) -> str:
    """Escapes a value for HTML text and quoted attributes."""
    return html.escape("" if value is None else str(value), quote=True)


DEFAULT_CSS = """
:root{--bg:#f7f6fb;--card:#fff;--fg:#1d1b26;--muted:#6b6880;--line:#e4e1ee;--accent:#7c3aed;--alarm:#b42318;--alarmbg:#fdecea;--warn:#8a5a00;--warnbg:#fff6e0;--ok:#127a3d}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#14121b;--card:#1d1a27;--fg:#ece9f5;--muted:#a19db5;--line:#2e2a3c;--accent:#b794f6;--alarm:#ff8a80;--alarmbg:#3a1a1a;--warn:#ffcf70;--warnbg:#3a2e12;--ok:#6fdc9a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:960px;margin:0 auto;padding:16px}h1{margin:0;font-size:1.4rem}.meta{color:var(--muted);font-size:.9rem}
.state{display:inline-block;padding:2px 10px;border-radius:999px;background:var(--card);border:1px solid var(--line);font-weight:600}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin:12px 0}h2{font-size:1rem;margin:0 0 8px}
ul,ol{margin:0;padding-left:20px}li{margin:4px 0}.quiet{color:var(--muted)}a{color:var(--accent)}
#action{border:2px solid var(--alarm);background:var(--alarmbg)}#action.none{border:1px solid var(--line);background:var(--card)}
.warn{color:var(--warn);background:var(--warnbg);padding:0 6px;border-radius:4px;font-weight:600}
.ms.complete{color:var(--ok);font-weight:600}.ms.in_progress{color:var(--accent);font-weight:600}.ms.blocked{color:var(--alarm);font-weight:600}
dl{margin:0}dt{font-weight:600}dd{margin:0 0 6px;overflow-wrap:anywhere}.grid{display:grid;gap:0 12px;grid-template-columns:1fr}
@media(min-width:760px){.grid{grid-template-columns:1fr 1fr}}#fresh{font-size:.85rem}
"""

_SCRIPT = """
(function () {
  var taskId = __TASK__;
  var shown = __UPDATED__;
  var interval = __INTERVAL__;
  var note = document.getElementById('fresh');
  function say(text) { if (note) note.textContent = text; }
  async function check() {
    try {
      var response = await fetch('status.json?ts=' + Date.now(), { cache: 'no-store' });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      var current = await response.json();
      if (current.task_id !== taskId) { say('status.json belongs to a different task: this view may be wrong'); return; }
      if (current.updated_at !== shown) { __RELOAD__; return; }
      say('live, checked ' + new Date().toLocaleTimeString());
    } catch (error) {
      say('could not refresh (' + error.message + '): this view may be stale');
    }
  }
  if (location.protocol.indexOf('http') === 0) { check(); setInterval(check, interval); }
  else { say('offline snapshot'); }
})();
"""


def _js_value(value: Any) -> str:
    """A JSON literal that is safe inside an inline script element."""
    return (
        json.dumps(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def polling_script(task_id: str, updated_at: str, interval_seconds: float = 15, *, reload: str = "replace") -> str:
    """The script that polls `status.json` beside the page.

    When the file's `updated_at` differs from the one the page was rendered from, the page reloads: `reload="replace"`
    uses `location.replace` with a cache-busting query, `reload="reload"` uses `location.reload()`. A `task_id` that does
    not match is reported on the page and does not reload. Over `file:` the page says it is an offline snapshot.
    """
    if reload not in ("replace", "reload"):
        raise ValueError('reload must be "replace" or "reload"')
    if not interval_seconds or interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    action = "location.replace(location.pathname + '?ts=' + Date.now())" if reload == "replace" else "location.reload()"
    return (
        _SCRIPT.replace("__TASK__", _js_value(task_id))
        .replace("__UPDATED__", _js_value(updated_at))
        .replace("__INTERVAL__", str(int(interval_seconds * 1000)))
        .replace("__RELOAD__", action)
    )


def _list(items: list[str], empty: str) -> str:
    return "".join(f"<li>{item}</li>" for item in items) or f'<li class="quiet">{esc(empty)}</li>'


def _definitions(pairs: list[tuple[str, str]]) -> str:
    return "".join(f"<dt>{esc(key)}</dt><dd>{esc(value)}</dd>" for key, value in pairs) or '<p class="quiet">None recorded.</p>'


def render_html(
    state: Mapping[str, Any],
    *,
    css: str = DEFAULT_CSS,
    title: str | None = None,
    poll_seconds: float | None = 15,
    tz: str | None = None,
    link_resolver: Callable[[str], str] | None = None,
    reload: str = "replace",
) -> str:
    """Renders the status as one self-contained HTML page. Every value from the status is escaped.

    The page carries `dashboard-task-id` and `dashboard-updated-at` meta tags, which the endpoint check reads.
    `poll_seconds` sets how often the page checks `status.json`; `None` or 0 makes a static snapshot with no script.
    `css` replaces the default stylesheet. `title` replaces the status title in the page title. `tz` shows times in that
    IANA zone. `link_resolver` turns an output link into the link to show and may raise to refuse one; the result is escaped.
    """
    s = normalize_status(state)
    resolve = link_resolver or (lambda link: link)
    shown_time = format_time(s["updated_at"], tz)

    actions = _list(
        [
            f"<strong>{esc(a['need'])}</strong>"
            + (f"<br>{esc(a['reason'])}" if a["reason"] else "")
            + (f"<br><em>Do this:</em> {esc(a['action'])}" if a["action"] else "")
            + (f"<br><span class=\"quiet\">Default if no answer: {esc(a['default'])}</span>" if a["default"] else "")
            for a in s["action_required"]
        ],
        "No action required from you right now.",
    )
    milestones = _list(
        [
            f"<span class=\"ms {esc(m['status'])}\">{esc(MILESTONE_LABELS.get(m['status'], m['status']))}</span> {esc(m['name'])}"
            + (f" <span class=\"quiet\">· {esc(m['note'])}</span>" if m["note"] else "")
            for m in s["milestones"]
        ],
        "None",
    )
    blockers = _list(
        [
            f"<strong>{esc(b['cause'])}</strong>"
            + (f"<br>Impact: {esc(b['impact'])}" if b["impact"] else "")
            + (f" · Owner: {esc(b['owner'])}" if b["owner"] else "")
            + (f"<br>Recovery: {esc(b['recovery'])}" if b["recovery"] else "")
            + (f"<br><span class=\"quiet\">Continuing meanwhile: {esc(b['independent_work'])}</span>" if b["independent_work"] else "")
            for b in s["blockers"]
        ],
        "None.",
    )
    warnings = _list(
        [(f"<span class=\"warn\">{esc(w['label'])}</span> " if w["label"] else "") + esc(w["text"]) for w in s["warnings"]],
        "None.",
    )
    decisions = _list(
        [
            f"<strong>{esc(d['decision'])}</strong>"
            + (
                f" <span class=\"quiet\">({esc(' · '.join(part for part in (format_time(d['time'], tz), d['status'], d['reversibility']) if part))})</span>"
                if any((d["time"], d["status"], d["reversibility"]))
                else ""
            )
            + (f"<br>{esc(d['rationale'])}" if d["rationale"] else "")
            for d in s["decisions"]
        ],
        "None",
    )
    outputs = _list(
        [
            (f"<a href=\"{esc(resolve(o['link']))}\">{esc(o['label'])}</a>" if o["link"] else esc(o["label"]))
            + (f" <span class=\"quiet\">· {esc(o['note'])}</span>" if o["note"] else "")
            for o in s["outputs"]
        ],
        "None yet",
    )
    next_up = "".join(f"<li>{esc(step)}</li>" for step in s["next_up"]) or '<li class="quiet">Nothing queued.</li>'
    activity = _list(
        [
            (f"<span class=\"quiet\">{esc(format_time(a['time'], tz))}</span> " if a["time"] else "") + esc(a["event"])
            for a in reversed(s["activity"])
        ],
        "None",
    )

    state_badge = f'<span class="state">{esc(STATE_LABELS.get(s["state"], s["state"]))}</span>' if s["state"] else ""
    phase = f" Phase: {esc(s['phase'])}" if s["phase"] else ""
    detail = " · ".join(
        part
        for part in (
            f"Updated {esc(shown_time)}",
            esc(s["repository"]) if s["repository"] else "",
            f"branch {esc(s['branch'])}" if s["branch"] else "",
        )
        if part
    )
    freshness = '<span id="fresh">live check pending</span>' if poll_seconds else '<span id="fresh">saved snapshot</span>'
    script = f"<script>{polling_script(s['task_id'], s['updated_at'], poll_seconds, reload=reload)}</script>" if poll_seconds else ""
    walk_away = (
        f'<section><h2>Walk-away snapshot</h2><dl>{_definitions(s["walk_away"])}</dl></section>' if s["walk_away"] else ""
    )
    delivery = (
        f'<section><h2>Delivery and persistence</h2><dl>{_definitions(s["delivery"])}</dl></section>' if s["delivery"] else ""
    )
    bottom = f'<div class="grid">{walk_away}{delivery}</div>' if (walk_away or delivery) else ""
    summary = f'<p class="meta">{esc(s["summary"])}</p>' if s["summary"] else ""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="dashboard-task-id" content="{esc(s['task_id'])}">
<meta name="dashboard-updated-at" content="{esc(s['updated_at'])}">
<title>{esc(title or s['title'])}</title>
<link rel="icon" href="data:,">
<style>{css}</style></head><body><main>
<header><h1>{esc(s['title'])}</h1>
<p>{state_badge}{phase}</p>
<p class="meta">{detail} · {freshness}</p>{summary}</header>
<section id="action" class="{'' if s['action_required'] else 'none'}"><h2>Action required</h2><ul>{actions}</ul></section>
<section><h2>Current activity</h2><p style="margin:0">{esc(s['current_activity']) or '<span class="quiet">Nothing running.</span>'}</p></section>
<div class="grid"><section><h2>Milestones</h2><ul>{milestones}</ul></section><section><h2>Next up</h2><ol>{next_up}</ol></section></div>
<div class="grid"><section><h2>Blockers</h2><ul>{blockers}</ul></section><section><h2>Warnings</h2><ul>{warnings}</ul></section></div>
<section><h2>Decisions</h2><ul>{decisions}</ul></section>
<section><h2>Outputs</h2><ul>{outputs}</ul></section>
<section><h2>Activity</h2><ul>{activity}</ul></section>
{bottom}
</main>
{script}</body></html>
"""
