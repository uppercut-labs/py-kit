"""Backups of a SQLite database that is in use: take, copy to a second place, verify, prune and restore.

from pathlib import Path
from uppercut_sqlite_backup_set import Keep, copy_backups, prune, take

take(Path("data/app.db"), Path("backups"))
copy_backups(Path("backups"), "drive:app-backups")
prune(Path("backups"), Keep(days=7, weeks=4, months=12))
"""

from uppercut_sqlite_backup_set.backups import (
    Backup,
    BackupError,
    list_backups,
    restore,
    take,
    verify,
    verify_folder,
)
from uppercut_sqlite_backup_set.retention import Keep, Plan, parse_keep, plan_retention, prune
from uppercut_sqlite_backup_set.second_copy import CopyResult, copy_backups

__all__ = [
    "Backup",
    "BackupError",
    "CopyResult",
    "Keep",
    "Plan",
    "copy_backups",
    "list_backups",
    "parse_keep",
    "plan_retention",
    "prune",
    "restore",
    "take",
    "verify",
    "verify_folder",
]
