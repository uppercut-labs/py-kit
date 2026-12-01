import pytest

from uppercut_agent_dashboard import StatusError, format_time, normalize_status


def test_requires_task_id_and_updated_at():
    with pytest.raises(StatusError, match="task_id"):
        normalize_status({"updated_at": "x"})
    with pytest.raises(StatusError, match="updated_at"):
        normalize_status({"task_id": "t"})
    with pytest.raises(StatusError, match="task_id"):
        normalize_status({"task_id": "  ", "updated_at": "x"})
    with pytest.raises(StatusError, match="JSON object"):
        normalize_status([])  # type: ignore[arg-type]


def test_minimal_status_gets_empty_sections():
    s = normalize_status({"task_id": "t", "updated_at": "u"})
    assert s["title"] == "t"
    assert s["action_required"] == []
    assert s["milestones"] == []
    assert s["walk_away"] == []
    assert s["delivery"] == []
    assert s["current_activity"] == ""


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, []),
        ("", []),
        (False, []),
        ([], []),
        ("Pick one", [{"need": "Pick one", "reason": "", "action": "", "default": ""}]),
        ({"need": "N", "reason": "R", "action": "A"}, [{"need": "N", "reason": "R", "action": "A", "default": ""}]),
        ({"needed": False, "title": "ignored"}, []),
        (
            {"needed": True, "title": "T", "smallest_action": "S", "permitted_default": "D"},
            [{"need": "T", "reason": "", "action": "S", "default": "D"}],
        ),
        ([{"need": "One"}, "Two"], [
            {"need": "One", "reason": "", "action": "", "default": ""},
            {"need": "Two", "reason": "", "action": "", "default": ""},
        ]),
    ],
)
def test_action_required_in_every_shape(value, expected):
    assert normalize_status({"task_id": "t", "updated_at": "u", "action_required": value})["action_required"] == expected


def test_milestone_names_and_status_spellings():
    s = normalize_status(
        {
            "task_id": "t",
            "updated_at": "u",
            "milestones": [
                {"name": "A", "status": "complete"},
                {"title": "B", "state": "In progress", "detail": "half"},
                {"label": "C"},
                "D",
            ],
        }
    )
    assert [(m["name"], m["status"], m["note"]) for m in s["milestones"]] == [
        ("A", "complete", ""),
        ("B", "in_progress", "half"),
        ("C", "pending", ""),
        ("D", "pending", ""),
    ]


def test_activity_log_alias_and_walk_away_snapshot_alias():
    s = normalize_status(
        {
            "task_id": "t",
            "updated_at": "u",
            "activity_log": [{"at": "2026-01-01T00:00:00Z", "event": "went"}],
            "walk_away_snapshot": {"last_verified_good": "ok", "touched": ["a", "b"], "user_action": "nothing"},
        }
    )
    assert s["activity"] == [{"time": "2026-01-01T00:00:00Z", "event": "went"}]
    assert s["walk_away"] == [("Last verified good state", "ok"), ("Touched", "a; b"), ("Input needed", "nothing")]


def test_reversible_boolean_becomes_text():
    s = normalize_status(
        {
            "task_id": "t",
            "updated_at": "u",
            "decisions": [
                {"title": "A", "reversible": True, "at": "x"},
                {"decision": "B", "reversible": False},
                {"decision": "C", "reversibility": "one way"},
            ],
        }
    )
    assert [d["reversibility"] for d in s["decisions"]] == ["reversible", "not reversible", "one way"]
    assert s["decisions"][0]["time"] == "x"


def test_output_link_aliases_and_title():
    s = normalize_status(
        {
            "task_id": "t",
            "updated_at": "u",
            "task": "Named by task",
            "outputs": [{"title": "A", "href": "a.md"}, {"label": "B", "path": "b.md"}, {"name": "C", "url": "https://x.test"}, "D"],
        }
    )
    assert s["title"] == "Named by task"
    assert [(o["label"], o["link"]) for o in s["outputs"]] == [("A", "a.md"), ("B", "b.md"), ("C", "https://x.test"), ("D", "")]


def test_current_activity_object_and_blockers_as_strings():
    s = normalize_status(
        {
            "task_id": "t",
            "updated_at": "u",
            "current_activity": {"operation": "Compiling.", "checkpoint": "after tests"},
            "blockers": ["No key"],
            "warnings": ["Careful"],
        }
    )
    assert s["current_activity"] == "Compiling. Next checkpoint: after tests"
    assert s["blockers"][0]["cause"] == "No key"
    assert s["warnings"][0]["text"] == "Careful"


def test_delivery_pairs_skip_empty_values():
    s = normalize_status({"task_id": "t", "updated_at": "u", "delivery": {"surface": "tailnet", "limitation": "", "last_verified_at": "now"}})
    assert s["delivery"] == [("Mode", "tailnet"), ("Last endpoint check", "now")]


class TestFormatTime:
    def test_without_zone_or_value_it_is_unchanged(self):
        assert format_time("2026-01-01T00:00:00Z") == "2026-01-01T00:00:00Z"
        assert format_time("", "UTC") == ""

    def test_converts_to_the_named_zone(self):
        pytest.importorskip("zoneinfo")
        text = format_time("2026-07-01T18:00:00Z", "UTC")
        assert text.startswith("Jul 01, 06:00 PM")

    def test_unparsable_or_naive_values_are_unchanged(self):
        assert format_time("yesterday", "UTC") == "yesterday"
        assert format_time("2026-07-01T18:00:00", "UTC") == "2026-07-01T18:00:00"

    def test_unknown_zone_is_unchanged(self):
        assert format_time("2026-07-01T18:00:00Z", "Not/AZone") == "2026-07-01T18:00:00Z"
