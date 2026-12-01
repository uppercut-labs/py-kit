import copy

import pytest

FULL_STATUS = {
    "task_id": "task-example",
    "title": "Example build",
    "state": "working",
    "phase": "Build",
    "updated_at": "2026-09-29T19:00:00Z",
    "repository": "https://github.com/example/repo",
    "branch": "main",
    "action_required": [
        {"need": "Pick a name", "reason": "The page needs one.", "action": "Reply with a name.", "default": "Use Example."}
    ],
    "current_activity": "Rendering the page.",
    "milestones": [
        {"name": "Plan", "status": "complete", "note": "approved"},
        {"name": "Build", "status": "in_progress"},
        {"name": "Ship", "status": "pending"},
    ],
    "blockers": [
        {"cause": "Waiting on a key", "impact": "No deploy", "owner": "Someone", "recovery": "Provide the key", "independent_work": "Tests"}
    ],
    "warnings": [{"label": "Slow", "text": "The build takes a while."}],
    "decisions": [
        {"time": "2026-09-29T18:00:00Z", "decision": "Use Python", "status": "accepted", "reversibility": "reversible", "rationale": "Fits the team."}
    ],
    "outputs": [{"label": "Report", "link": "reports/out.md", "note": "first draft"}],
    "next_up": ["Write tests", "Ship it"],
    "activity": [
        {"time": "2026-09-29T17:00:00Z", "event": "Started"},
        {"time": "2026-09-29T18:30:00Z", "event": "Built the page"},
    ],
    "walk_away": {
        "last_good": "commit abc",
        "unfinished": "none",
        "next_safe_step": "run the tests",
        "touched": "src/",
        "processes": "none",
        "input_needed": "none",
    },
    "delivery": {
        "mode": "local",
        "url": "http://127.0.0.1:4000/",
        "last_verified": "2026-09-29T18:59:00Z",
        "persistence": "committed",
        "limitations": "snapshot only",
    },
}


@pytest.fixture
def status():
    return copy.deepcopy(FULL_STATUS)
