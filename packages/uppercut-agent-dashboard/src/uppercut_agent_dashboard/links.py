"""Validation of the links a dashboard shows for its outputs."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

__all__ = ["LinkError", "safe_output_link"]


class LinkError(ValueError):
    """An output link that must not be shown."""


def _lexical(text: str) -> str:
    """Collapses `.` and `..` without touching the disk; refuses a path that climbs out of its start."""
    parts: list[str] = []
    for part in PurePosixPath(text).parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise LinkError(f"Output link {text!r} points outside the project.")
            parts.pop()
        else:
            parts.append(part)
    if not parts:
        raise LinkError(f"Output link {text!r} points at the project root, not at a file.")
    return "/".join(parts)


def safe_output_link(
    path: str,
    root: Path | str | None = None,
    *,
    repo_url: str | None = None,
    branch: str = "main",
    allow_external: bool = False,
) -> str:
    """Checks that an output link is a relative file path inside the project and returns the link to show.

    Refused with LinkError: an empty link, absolute paths and drive letters, any URL scheme (`javascript:` and `file:`
    included), a query or fragment, control characters, and any path that leaves the project through `..`.
    With `allow_external`, an `http://` or `https://` URL is returned unchanged.

    `root` is the project directory. When given, the link is resolved against it on disk (so a symlink that escapes is
    refused); otherwise only the text is checked. With `repo_url`, the path is mapped to `<repo_url>/blob/<branch>/<path>`.
    Otherwise the percent-encoded relative path is returned.
    """
    text = str(path).strip()
    if not text:
        raise LinkError("Output link is empty.")
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise LinkError("Output link has control characters.")
    parsed = urlsplit(text)
    if parsed.scheme or parsed.netloc:
        if allow_external and parsed.scheme in ("http", "https") and parsed.netloc:
            return text
        raise LinkError(f"Output link {text!r} must be a relative file path, not a URL.")
    if "?" in text or "#" in text:
        raise LinkError(f"Output link {text!r} must not have a query or fragment.")
    if text.startswith(("/", "\\")) or "\\" in text:
        raise LinkError(f"Output link {text!r} must be relative and use forward slashes.")

    relative = _lexical(text)
    if root is not None:
        base = Path(root).resolve()
        try:
            relative = (base / relative).resolve().relative_to(base).as_posix()
        except ValueError:
            raise LinkError(f"Output link {text!r} resolves outside the project.") from None
        if relative in ("", "."):
            raise LinkError(f"Output link {text!r} points at the project root, not at a file.")

    encoded = quote(relative, safe="/@+,=-._~")
    if repo_url is not None:
        if urlsplit(repo_url).scheme not in ("http", "https"):
            raise LinkError("repo_url must be an http:// or https:// URL.")
        return f"{repo_url.rstrip('/')}/blob/{quote(branch, safe='/-._~')}/{encoded}"
    return encoded
