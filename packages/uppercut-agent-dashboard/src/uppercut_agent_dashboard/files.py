"""Reading status.json and writing STATUS.md and index.html next to it."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from .htmlview import DEFAULT_CSS, render_html
from .links import safe_output_link
from .markdown import render_markdown
from .status import StatusError, normalize_status

__all__ = ["atomic_write_text", "load_status", "render_dir"]


def atomic_write_text(path: Path | str, text: str) -> None:
    """Writes UTF-8 text with LF line endings so a reader never sees a half-written file."""
    target = Path(path)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def load_status(directory: Path | str) -> dict[str, Any]:
    """Reads `status.json` from a dashboard directory. A UTF-8 byte order mark is accepted."""
    path = Path(directory) / "status.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise StatusError(f"{path} does not exist") from None
    except json.JSONDecodeError as error:
        raise StatusError(f"{path} is not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise StatusError(f"{path} must hold a JSON object")
    return data


def render_dir(
    directory: Path | str,
    *,
    css: str = DEFAULT_CSS,
    title: str | None = None,
    poll_seconds: float | None = 15,
    tz: str | None = None,
    project_root: Path | str | None = None,
    repo_url: str | None = None,
    branch: str = "main",
    allow_external_links: bool = False,
    reload: str = "replace",
    check: bool = False,
) -> list[Path]:
    """Renders `STATUS.md` and `index.html` from `status.json` in `directory` and returns the two paths.

    Output links are validated with `safe_output_link`: they must be relative file paths inside `project_root`
    (default: `directory`), written relative to `project_root`. With `repo_url` they are shown as
    `<repo_url>/blob/<branch>/<path>`; otherwise they are rewritten to be relative to `directory`, where the page is
    served from. A bad link raises `LinkError` and nothing is written.

    With `check=True` nothing is written; a missing or out-of-date view raises StatusError.
    """
    folder = Path(directory)
    state = load_status(folder)
    normalize_status(state)  # fail on a bad status before touching any file
    root = Path(project_root) if project_root is not None else folder

    def resolver(link: str) -> str:
        shown = safe_output_link(link, root, repo_url=repo_url, branch=branch, allow_external=allow_external_links)
        if repo_url is None and project_root is not None and not urlsplit(shown).scheme:
            # The link is relative to the project root, but the page sits in the dashboard folder.
            relative = os.path.relpath(root.resolve() / unquote(shown), folder.resolve())
            return quote(Path(relative).as_posix(), safe="/@+,=-._~")
        return shown

    # Validate every link up front so a refused link leaves both views untouched.
    for entry in normalize_status(state)["outputs"]:
        if entry["link"]:
            resolver(entry["link"])

    views: dict[str, str] = {
        "STATUS.md": render_markdown(state, tz=tz, link_resolver=resolver),
        "index.html": render_html(state, css=css, title=title, poll_seconds=poll_seconds, tz=tz, link_resolver=resolver, reload=reload),
    }
    paths = [folder / name for name in views]
    if check:
        for name, expected in views.items():
            path = folder / name
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                raise StatusError(f"Generated view is missing or stale: {path}")
        return paths
    for name, content in views.items():
        atomic_write_text(folder / name, content)
    return paths

