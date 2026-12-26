"""The sqlite-backup-set command. Exit codes: 0 done, 1 it could not be done or a check failed, 2 wrong arguments."""

from __future__ import annotations

import argparse
import signal
import sys
from collections.abc import Sequence
from datetime import timedelta
from io import TextIOWrapper
from pathlib import Path

from uppercut_sqlite_backup_set.backups import Backup, BackupError, restore, take, verify_folder
from uppercut_sqlite_backup_set.retention import Keep, Plan, parse_keep, prune
from uppercut_sqlite_backup_set.second_copy import CopyResult, copy_backups


def _keep(text: str) -> Keep:
    try:
        return parse_keep(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="sqlite-backup-set", description="Back up a SQLite database that is in use."
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)
    name_help: str = "only backups of this name"

    command: argparse.ArgumentParser = commands.add_parser("take", help="copy the database into the folder")
    command.add_argument("database", type=Path)
    command.add_argument("folder", type=Path)
    command.add_argument("--name", help="the backups' name, by default the database's file name without its ending")
    command.add_argument("--wait", type=float, default=60, metavar="SECONDS", help="how long to wait for a lock")

    command = commands.add_parser("copy", help="copy what a second place does not have yet, and check it there")
    command.add_argument("folder", type=Path)
    command.add_argument("destination", help="a folder, or an rclone remote such as drive:backups")
    command.add_argument("--name", help=name_help)
    command.add_argument("--rclone", help="path of the rclone program")

    command = commands.add_parser("verify", help="check every backup in the folder")
    command.add_argument("folder", type=Path)
    command.add_argument("--name", help=name_help)
    command.add_argument("--max-age", type=float, metavar="HOURS", help="fail when the newest backup is older")

    command = commands.add_parser("prune", help="remove the backups that are not worth keeping")
    command.add_argument("folder", type=Path)
    command.add_argument("--keep", type=_keep, required=True, metavar="7d,4w,12m", help="days, weeks and months")
    command.add_argument("--name", help=name_help)
    command.add_argument("--dry-run", action="store_true", help="only say what would be removed")

    command = commands.add_parser("restore", help="verify a backup and put it in place of a database")
    command.add_argument("backup", type=Path)
    command.add_argument("database", type=Path)
    command.add_argument("--replace", action="store_true", help="rename an existing database first")
    return parser


def _say_plan(plan: Plan, dry_run: bool) -> None:
    for backup in plan.removed:
        print(f"{'would remove' if dry_run else 'removed'} {backup.path.name}")
    print(
        f"{'would keep' if dry_run else 'kept'} {len(plan.kept)}, {'would remove' if dry_run else 'removed'} {len(plan.removed)}"
    )


def _run(options: argparse.Namespace) -> None:
    if options.command == "take":
        print(take(options.database, options.folder, name=options.name, wait_seconds=options.wait).path)
    elif options.command == "copy":
        result: CopyResult = copy_backups(options.folder, options.destination, name=options.name, rclone=options.rclone)
        for backup in result.copied:
            print(f"copied {backup.path.name}")
        print(f"copied {len(result.copied)}, already there {len(result.present)}")
    elif options.command == "verify":
        max_age: timedelta | None = None if options.max_age is None else timedelta(hours=options.max_age)
        good: tuple[Backup, ...] = verify_folder(options.folder, name=options.name, max_age=max_age)
        print(f"{len(good)} good, the newest is {good[0].path.name}")
    elif options.command == "prune":
        _say_plan(prune(options.folder, options.keep, name=options.name, dry_run=options.dry_run), options.dry_run)
    else:
        aside: Path | None = restore(options.backup, options.database, replace=options.replace)
        print(f"restored {options.database}" + (f"; the old one is {aside}" if aside else ""))


def _stop(_signal: int, _frame: object) -> None:
    raise SystemExit(143)


def main(arguments: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            # Windows would take another encoding for a pipe.
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    options: argparse.Namespace = _parser().parse_args(arguments)
    # launchd and systemd stop a job with SIGTERM, which would skip the clean-up.
    signal.signal(signal.SIGTERM, _stop)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, _stop)
    try:
        _run(options)
    except (BackupError, OSError) as error:
        print(f"sqlite-backup-set: {error}", file=sys.stderr)
        return 1
    return 0
