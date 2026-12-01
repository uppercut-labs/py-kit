import re
from html.parser import HTMLParser

import pytest

from uppercut_agent_dashboard import esc, polling_script, render_html, render_markdown, safe_output_link


class Markers(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.scripts = 0
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "meta" and dict(attrs).get("name"):
            self.meta.setdefault(dict(attrs)["name"], []).append(dict(attrs).get("content"))
        if tag == "script":
            self.scripts += 1


def parse(page):
    parser = Markers()
    parser.feed(page)
    parser.close()
    return parser


class TestEsc:
    def test_escapes_markup_and_quotes(self):
        assert esc('<b>"a" & \'b\'</b>') == "&lt;b&gt;&quot;a&quot; &amp; &#x27;b&#x27;&lt;/b&gt;"

    def test_none_is_empty_and_numbers_are_text(self):
        assert esc(None) == ""
        assert esc(5) == "5"


class TestMarkdown:
    def test_renders_every_section_in_order(self, status):
        md = render_markdown(status)
        headings = re.findall(r"^## (.+)$", md, re.M)
        assert headings == [
            "Action required",
            "Current activity",
            "Milestones",
            "Blockers",
            "Warnings",
            "Decisions",
            "Outputs",
            "Next up",
            "Activity",
            "Walk-away snapshot",
            "Delivery and persistence",
        ]
        assert md.startswith("# Example build\n")
        assert md.endswith("\n") and not md.endswith("\n\n")

    def test_content_of_each_section(self, status):
        md = render_markdown(status)
        assert "State: **working** · Phase: Build · Updated: 2026-09-29T19:00:00Z" in md
        assert "- **Pick a name**: The page needs one. Smallest action: Reply with a name. Default if no answer: Use Example." in md
        assert "- [complete] Plan (approved)" in md
        assert "- [in progress] Build" in md
        assert "- Waiting on a key Impact: No deploy Owner: Someone Recovery: Provide the key Meanwhile: Tests" in md
        assert "- (Slow) The build takes a while." in md
        assert "- 2026-09-29T18:00:00Z: Use Python (accepted; reversible). Fits the team." in md
        assert "- [Report](<reports/out.md>): first draft" in md
        assert "1. Write tests" in md and "2. Ship it" in md
        assert "- Last verified good state: commit abc" in md
        assert "- Mode: local" in md

    def test_empty_sections_say_so(self):
        md = render_markdown({"task_id": "t", "updated_at": "u"})
        assert "No action required from you right now." in md
        assert md.count("None.") >= 3
        assert "Walk-away" not in md

    def test_link_labels_are_escaped_and_links_resolved(self, status):
        status["outputs"] = [{"label": "a [b] c", "link": "x.md"}]
        md = render_markdown(status, link_resolver=lambda link: "https://example.test/" + link)
        assert "[a \\[b\\] c](<https://example.test/x.md>)" in md

    def test_a_refused_link_raises(self, status):
        status["outputs"] = [{"label": "bad", "link": "../../etc/passwd"}]
        with pytest.raises(ValueError):
            render_markdown(status, link_resolver=lambda link: safe_output_link(link))

    def test_times_follow_the_zone(self, status):
        md = render_markdown(status, tz="UTC")
        assert "Updated: Sep 29, 07:00 PM UTC" in md


class TestHtml:
    def test_identity_meta_tags_and_title(self, status):
        page = render_html(status)
        parsed = parse(page)
        assert parsed.meta["dashboard-task-id"] == ["task-example"]
        assert parsed.meta["dashboard-updated-at"] == ["2026-09-29T19:00:00Z"]
        assert "<title>Example build</title>" in page
        assert page.startswith("<!doctype html>")

    def test_custom_title_and_css(self, status):
        page = render_html(status, title="Custom", css="body{color:red}")
        assert "<title>Custom</title>" in page
        assert "<style>body{color:red}</style>" in page
        assert "--accent" not in page

    def test_every_value_is_escaped(self, status):
        evil = '<img src=x onerror=alert(1)>"\''
        status["title"] = evil
        status["current_activity"] = evil
        status["action_required"] = [{"need": evil, "reason": evil, "action": evil, "default": evil}]
        status["milestones"] = [{"name": evil, "status": evil, "note": evil}]
        status["blockers"] = [{"cause": evil, "impact": evil, "owner": evil, "recovery": evil, "independent_work": evil}]
        status["warnings"] = [{"label": evil, "text": evil}]
        status["decisions"] = [{"time": evil, "decision": evil, "status": evil, "reversibility": evil, "rationale": evil}]
        status["outputs"] = [{"label": evil, "link": "ok.md", "note": evil}]
        status["next_up"] = [evil]
        status["activity"] = [{"time": evil, "event": evil}]
        status["walk_away"] = {"last_good": evil}
        status["delivery"] = {"mode": evil}
        status["task_id"] = evil
        status["updated_at"] = evil
        status["repository"] = evil
        status["branch"] = evil
        status["state"] = evil
        status["phase"] = evil
        page = render_html(status, poll_seconds=None)
        parsed = parse(page)
        tags = {tag for tag, _ in parsed.tags}
        assert "img" not in tags
        assert parsed.scripts == 0
        assert not [name for _, attrs in parsed.tags for name in attrs if name.startswith("on")]
        assert "<img" not in page

    def test_link_is_escaped_inside_the_attribute(self, status):
        status["outputs"] = [{"label": "L", "link": "x.md"}]
        page = render_html(status, link_resolver=lambda link: 'a"onmouseover="x')
        assert 'href="a&quot;onmouseover=&quot;x"' in page
        anchors = [attrs for tag, attrs in parse(page).tags if tag == "a"]
        assert anchors == [{"href": 'a"onmouseover="x'}]

    def test_sections_and_empty_states(self):
        page = render_html({"task_id": "t", "updated_at": "u"})
        assert "No action required from you right now." in page
        assert 'class="none"' in page
        assert "Walk-away snapshot" not in page
        assert "Nothing running." in page

    def test_action_section_is_marked_when_something_is_needed(self, status):
        page = render_html(status)
        assert '<section id="action" class="">' in page
        assert "Do this:" in page and "Default if no answer: Use Example." in page

    def test_milestone_status_labels(self, status):
        page = render_html(status)
        assert '<span class="ms in_progress">In progress</span>' in page
        assert '<span class="ms complete">Complete</span>' in page

    def test_activity_is_newest_first(self, status):
        page = render_html(status)
        assert page.index("Built the page") < page.index("Started")

    def test_polling_script_is_included_by_default_and_omitted_for_snapshots(self, status):
        assert parse(render_html(status)).scripts == 1
        snapshot = render_html(status, poll_seconds=None)
        assert parse(snapshot).scripts == 0
        assert "saved snapshot" in snapshot
        assert parse(render_html(status, poll_seconds=0)).scripts == 0

    def test_poll_interval_and_reload_mode_reach_the_script(self, status):
        page = render_html(status, poll_seconds=30, reload="reload")
        assert "var interval = 30000;" in page
        assert "location.reload()" in page

    def test_times_follow_the_zone(self, status):
        assert "Updated Sep 29, 07:00 PM UTC" in render_html(status, tz="UTC")


class TestPollingScript:
    def test_defaults(self):
        script = polling_script("task-1", "2026-01-01T00:00:00Z")
        assert 'var taskId = "task-1";' in script
        assert 'var shown = "2026-01-01T00:00:00Z";' in script
        assert "var interval = 15000;" in script
        assert "location.replace(location.pathname + '?ts=' + Date.now())" in script
        assert "offline snapshot" in script
        assert "status.json?ts=" in script
        assert "__" not in script

    def test_values_cannot_close_the_script_element(self):
        script = polling_script('</script><script>alert(1)</script>', "a&b")
        assert "</script>" not in script
        assert "\\u003c/script\\u003e" in script
        assert "a\\u0026b" in script

    def test_line_separators_are_escaped(self):
        assert "\u2028" not in polling_script("a\u2028b", "u")

    @pytest.mark.parametrize("bad", [0, -1, None])
    def test_interval_must_be_positive(self, bad):
        with pytest.raises(ValueError):
            polling_script("t", "u", bad)

    def test_unknown_reload_mode(self):
        with pytest.raises(ValueError):
            polling_script("t", "u", reload="refresh")
