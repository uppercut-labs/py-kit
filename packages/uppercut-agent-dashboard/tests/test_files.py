import json
import os

import pytest

from uppercut_agent_dashboard import LinkError, StatusError, atomic_write_text, load_status, render_dir
from uppercut_agent_dashboard.cli import main
from uppercut_agent_dashboard.endpoint import verify_endpoint


def write_status(folder, data):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "status.json").write_text(json.dumps(data), encoding="utf-8")


class TestAtomicWrite:
    def test_writes_utf8_with_lf(self, tmp_path):
        target = tmp_path / "a.txt"
        atomic_write_text(target, "one\ntwo é\n")
        assert target.read_bytes() == "one\ntwo é\n".encode("utf-8")

    def test_replaces_an_existing_file_and_leaves_no_temporary_files(self, tmp_path):
        target = tmp_path / "a.txt"
        target.write_text("old")
        atomic_write_text(target, "new")
        assert target.read_text() == "new"
        assert os.listdir(tmp_path) == ["a.txt"]

    def test_a_failed_write_keeps_the_old_file(self, tmp_path, monkeypatch):
        target = tmp_path / "a.txt"
        target.write_text("old")

        def boom(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            atomic_write_text(target, "new")
        assert target.read_text() == "old"
        assert os.listdir(tmp_path) == ["a.txt"]


class TestLoadStatus:
    def test_reads_json_with_a_byte_order_mark(self, tmp_path):
        (tmp_path / "status.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"task_id": "t"}).encode())
        assert load_status(tmp_path) == {"task_id": "t"}

    def test_missing_invalid_and_non_object(self, tmp_path):
        with pytest.raises(StatusError, match="does not exist"):
            load_status(tmp_path)
        (tmp_path / "status.json").write_text("{nope")
        with pytest.raises(StatusError, match="not valid JSON"):
            load_status(tmp_path)
        (tmp_path / "status.json").write_text("[1]")
        with pytest.raises(StatusError, match="JSON object"):
            load_status(tmp_path)


class TestRenderDir:
    def test_writes_both_views(self, tmp_path, status):
        write_status(tmp_path, status)
        paths = render_dir(tmp_path)
        assert [p.name for p in paths] == ["STATUS.md", "index.html"]
        assert (tmp_path / "STATUS.md").read_text(encoding="utf-8").startswith("# Example build")
        assert 'name="dashboard-task-id" content="task-example"' in (tmp_path / "index.html").read_text(encoding="utf-8")

    def test_rendering_twice_gives_identical_files(self, tmp_path, status):
        write_status(tmp_path, status)
        render_dir(tmp_path)
        first = {n: (tmp_path / n).read_bytes() for n in ("STATUS.md", "index.html")}
        render_dir(tmp_path)
        assert first == {n: (tmp_path / n).read_bytes() for n in ("STATUS.md", "index.html")}

    def test_the_rendered_page_passes_the_endpoint_identity_check(self, tmp_path, status):
        # Serve the folder on a loopback port and run the same check that guards a tailnet mapping.
        import functools
        import threading
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        write_status(tmp_path, status)
        render_dir(tmp_path)
        handler = functools.partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
        handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify_endpoint(f"http://127.0.0.1:{server.server_port}/", "task-example", "2026-09-29T19:00:00Z")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_poll_zero_gives_a_static_page(self, tmp_path, status):
        write_status(tmp_path, status)
        render_dir(tmp_path, poll_seconds=0)
        assert "<script>" not in (tmp_path / "index.html").read_text(encoding="utf-8")

    def test_output_links_are_validated_before_anything_is_written(self, tmp_path, status):
        status["outputs"] = [{"label": "bad", "link": "../secret.md"}]
        write_status(tmp_path, status)
        with pytest.raises(LinkError):
            render_dir(tmp_path)
        assert not (tmp_path / "STATUS.md").exists()
        assert not (tmp_path / "index.html").exists()

    def test_repo_url_maps_links_to_blob_urls(self, tmp_path, status):
        write_status(tmp_path, status)
        render_dir(tmp_path, repo_url="https://github.com/example/repo", branch="main")
        assert "https://github.com/example/repo/blob/main/reports/out.md" in (tmp_path / "STATUS.md").read_text(encoding="utf-8")

    def test_external_links_need_permission(self, tmp_path, status):
        status["outputs"] = [{"label": "Site", "link": "https://example.test/x"}]
        write_status(tmp_path, status)
        with pytest.raises(LinkError):
            render_dir(tmp_path)
        render_dir(tmp_path, allow_external_links=True)
        assert "https://example.test/x" in (tmp_path / "index.html").read_text(encoding="utf-8")

    def test_links_are_relative_to_the_project_root_and_rewritten_for_the_page(self, tmp_path, status):
        project = tmp_path / "project"
        folder = project / "docs" / "dash"
        status["outputs"] = [{"label": "Readme", "link": "README.md"}, {"label": "Report", "link": "docs/dash/report.md"}]
        write_status(folder, status)
        render_dir(folder, project_root=project)
        page = (folder / "index.html").read_text(encoding="utf-8")
        assert '<a href="../../README.md">Readme</a>' in page
        assert '<a href="report.md">Report</a>' in page
        assert "(<../../README.md>)" in (folder / "STATUS.md").read_text(encoding="utf-8")

    def test_links_default_to_the_dashboard_folder_and_cannot_leave_it(self, tmp_path, status):
        folder = tmp_path / "docs" / "dash"
        status["outputs"] = [{"label": "Up", "link": "../README.md"}]
        write_status(folder, status)
        with pytest.raises(LinkError):
            render_dir(folder)
        status["outputs"] = [{"label": "Here", "link": "report.md"}]
        write_status(folder, status)
        render_dir(folder)
        assert '<a href="report.md">Here</a>' in (folder / "index.html").read_text(encoding="utf-8")

    def test_external_links_are_not_rewritten_when_allowed(self, tmp_path, status):
        project = tmp_path / "project"
        folder = project / "dash"
        status["outputs"] = [{"label": "Site", "link": "https://example.test/x"}]
        write_status(folder, status)
        render_dir(folder, project_root=project, allow_external_links=True)
        assert '<a href="https://example.test/x">Site</a>' in (folder / "index.html").read_text(encoding="utf-8")

    def test_a_bad_status_writes_nothing(self, tmp_path):
        write_status(tmp_path, {"title": "no ids"})
        with pytest.raises(StatusError):
            render_dir(tmp_path)
        assert sorted(os.listdir(tmp_path)) == ["status.json"]

    def test_check_mode_detects_missing_and_stale_views(self, tmp_path, status):
        write_status(tmp_path, status)
        with pytest.raises(StatusError, match="missing or stale"):
            render_dir(tmp_path, check=True)
        assert sorted(os.listdir(tmp_path)) == ["status.json"]
        render_dir(tmp_path)
        render_dir(tmp_path, check=True)
        status["updated_at"] = "2026-09-30T00:00:00Z"
        write_status(tmp_path, status)
        with pytest.raises(StatusError, match="missing or stale"):
            render_dir(tmp_path, check=True)

    def test_the_custom_stylesheet_and_title_are_used(self, tmp_path, status):
        write_status(tmp_path, status)
        render_dir(tmp_path, css="body{margin:0}", title="Mine")
        page = (tmp_path / "index.html").read_text(encoding="utf-8")
        assert "<style>body{margin:0}</style>" in page and "<title>Mine</title>" in page


class TestCli:
    def test_renders_and_prints_the_identity(self, tmp_path, status, capsys):
        write_status(tmp_path, status)
        assert main([str(tmp_path)]) == 0
        assert capsys.readouterr().out.strip() == "rendered task-example 2026-09-29T19:00:00Z"
        assert (tmp_path / "index.html").exists()

    def test_options_reach_the_renderer(self, tmp_path, status):
        write_status(tmp_path, status)
        css = tmp_path / "theme.css"
        css.write_text("body{margin:1px}")
        assert main([str(tmp_path), "--css", str(css), "--poll", "30", "--title", "Titled", "--reload", "reload"]) == 0
        page = (tmp_path / "index.html").read_text(encoding="utf-8")
        assert "body{margin:1px}" in page and "var interval = 30000;" in page and "<title>Titled</title>" in page
        assert main([str(tmp_path), "--poll", "0"]) == 0
        assert "<script>" not in (tmp_path / "index.html").read_text(encoding="utf-8")

    def test_check_flag(self, tmp_path, status, capsys):
        write_status(tmp_path, status)
        assert main([str(tmp_path), "--check"]) == 1
        assert "missing or stale" in capsys.readouterr().err
        assert main([str(tmp_path)]) == 0
        capsys.readouterr()
        assert main([str(tmp_path), "--check"]) == 0
        assert capsys.readouterr().out.startswith("up to date ")

    def test_errors_exit_one_with_a_message(self, tmp_path, capsys):
        assert main([str(tmp_path)]) == 1
        assert "does not exist" in capsys.readouterr().err
        assert main([str(tmp_path), "--css", str(tmp_path / "missing.css")]) == 1
