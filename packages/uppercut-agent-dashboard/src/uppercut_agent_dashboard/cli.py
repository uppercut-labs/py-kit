"""Command line: python -m uppercut_agent_dashboard <directory>."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .files import load_status, render_dir
from .htmlview import DEFAULT_CSS
from .links import LinkError
from .status import StatusError, normalize_status

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-dashboard",
        description="Render STATUS.md and index.html from status.json in a dashboard directory.",
    )
    parser.add_argument("directory", type=Path, help="Folder that holds status.json; the two views are written beside it")
    parser.add_argument("--css", type=Path, help="Stylesheet file to use instead of the default")
    parser.add_argument("--title", help="Page title (default: the status title)")
    parser.add_argument("--poll", type=float, default=15, metavar="SECONDS", help="How often the page checks status.json; 0 makes a static snapshot (default 15)")
    parser.add_argument("--tz", help="Show times in this IANA time zone, for example America/Chicago")
    parser.add_argument("--project-root", type=Path, help="Project folder that output links must stay inside (default: the dashboard folder)")
    parser.add_argument("--repo-url", help="Show output links as <repo-url>/blob/<branch>/<path>")
    parser.add_argument("--branch", default="main", help="Branch for --repo-url links (default main)")
    parser.add_argument("--allow-external-links", action="store_true", help="Allow http and https output links")
    parser.add_argument("--reload", choices=("replace", "reload"), default="replace", help="How the page reloads when the status changes")
    parser.add_argument("--check", action="store_true", help="Do not write; exit 1 if either view is missing or out of date")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        css = args.css.read_text(encoding="utf-8") if args.css else DEFAULT_CSS
        render_dir(
            args.directory,
            css=css,
            title=args.title,
            poll_seconds=args.poll or None,
            tz=args.tz,
            project_root=args.project_root,
            repo_url=args.repo_url,
            branch=args.branch,
            allow_external_links=args.allow_external_links,
            reload=args.reload,
            check=args.check,
        )
        state = normalize_status(load_status(args.directory))
    except (StatusError, LinkError, OSError, ValueError) as error:
        print(f"agent-dashboard: {error}", file=sys.stderr)
        return 1
    verb = "up to date" if args.check else "rendered"
    print(f"{verb} {state['task_id']} {state['updated_at']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
