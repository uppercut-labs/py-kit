import os

import pytest

from uppercut_agent_dashboard import LinkError, safe_output_link


@pytest.mark.parametrize(
    "link, expected",
    [
        ("report.md", "report.md"),
        ("./report.md", "report.md"),
        ("docs/out/report.md", "docs/out/report.md"),
        ("docs/../report.md", "report.md"),
        ("docs/a b.md", "docs/a%20b.md"),
    ],
)
def test_relative_paths_are_accepted_and_normalized(link, expected):
    assert safe_output_link(link) == expected


@pytest.mark.parametrize(
    "link",
    [
        "",
        "   ",
        "/etc/passwd",
        "\\windows\\system32",
        "C:\\Users\\x\\file.txt",
        "C:/Users/x/file.txt",
        "javascript:alert(1)",
        "data:text/html,<script>",
        "file:///etc/passwd",
        "//example.test/x",
        "https://example.test/x",
        "../outside.md",
        "docs/../../outside.md",
        "report.md?x=1",
        "report.md#top",
        "a\\b.md",
        "a\nb.md",
        ".",
        "docs/..",
    ],
)
def test_unsafe_links_are_refused(link):
    with pytest.raises(LinkError):
        safe_output_link(link)


def test_external_urls_need_permission_and_only_http():
    assert safe_output_link("https://example.test/x", allow_external=True) == "https://example.test/x"
    with pytest.raises(LinkError):
        safe_output_link("javascript:alert(1)", allow_external=True)
    with pytest.raises(LinkError):
        safe_output_link("ftp://example.test/x", allow_external=True)


def test_repo_url_maps_to_a_blob_link():
    assert safe_output_link("docs/a b.md", repo_url="https://github.com/o/r/", branch="main") == "https://github.com/o/r/blob/main/docs/a%20b.md"
    assert safe_output_link("x.md", repo_url="https://github.com/o/r", branch="feature/x") == "https://github.com/o/r/blob/feature/x/x.md"
    with pytest.raises(LinkError):
        safe_output_link("x.md", repo_url="javascript:alert(1)")


def test_root_is_checked_on_disk(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("x")
    assert safe_output_link("docs/a.md", tmp_path) == "docs/a.md"
    # A path that does not exist yet is still accepted: outputs are linked before they are written.
    assert safe_output_link("docs/new.md", tmp_path) == "docs/new.md"


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="needs symlinks")
def test_a_symlink_that_leaves_the_root_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x")
    root = tmp_path / "root"
    root.mkdir()
    os.symlink(outside, root / "link")
    with pytest.raises(LinkError, match="outside the project"):
        safe_output_link("link/secret.txt", root)
