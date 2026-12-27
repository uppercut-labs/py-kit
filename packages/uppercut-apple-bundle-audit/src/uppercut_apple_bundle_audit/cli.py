"""The apple-bundle-audit command."""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from .bundle import BundleError, Item, opened, read_items
from .check import problems_of
from .describe import as_json, facts_of, policy_of
from .policy import Policy, PolicyError, read_policy

EPILOG: Final[str] = """\
APP is a built .app, .appex or .framework, an .ipa, a .zip with one app, or an .xcarchive.

Exit code 0: nothing is wrong. 1: something is, one line each. 2: wrong use, no app, or a broken file.
"""


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    action: str = ""
    app: Path = Path()
    policy: Path | None = None


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="apple-bundle-audit",
        description="Read a built Apple app and check what is really in it. Works on any computer.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    actions: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    check: argparse.ArgumentParser = actions.add_parser("check", help="list what is wrong")
    check.add_argument("app", type=Path, metavar="APP")
    check.add_argument("--policy", type=Path, metavar="FILE", help="what this app has to be, as JSON")
    actions.add_parser("inspect", help="print what is in it as JSON").add_argument("app", type=Path, metavar="APP")
    actions.add_parser("policy", help="print a policy that this app passes, to start from").add_argument("app", type=Path, metavar="APP")
    return parser


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs one action and gives its exit code back."""
    options: Options = build_parser().parse_args(arguments, namespace=Options())
    show_any_name()
    try:
        policy: Policy | None = read_policy(options.policy) if options.policy is not None else None
        with opened(options.app) as app:
            items: list[Item] = read_items(app)
            if options.action == "inspect":
                _print_json([facts_of(item) for item in items])
                return 0
            if options.action == "policy":
                _print_json(policy_of(items))
                return 0
            problems: list[str] = problems_of(app, items, policy, datetime.now(timezone.utc))
            for problem in problems:
                print(problem)
            print(f"{app.name}: {len(problems) or 'no'} problem{'' if len(problems) == 1 else 's'} in {len(items)} part{'' if len(items) == 1 else 's'}")
            return 1 if problems else 0
    except (BundleError, PolicyError) as error:
        print(f"apple-bundle-audit: {error}", file=sys.stderr)
        return 2


def _print_json(value: object) -> None:
    print(json.dumps(value, indent=2, default=as_json))
