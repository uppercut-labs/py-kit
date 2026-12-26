"""Which backups to keep, and removing the rest."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from uppercut_sqlite_backup_set.backups import Backup, BackupError, list_backups

KEEP_PART: Final[re.Pattern[str]] = re.compile(r"(\d+)([dwm])")
RECENT: Final[timedelta] = timedelta(hours=24)


@dataclass(frozen=True)
class Keep:
    """How many days, then weeks, then months to keep one backup of."""

    days: int = 0
    weeks: int = 0
    months: int = 0


@dataclass(frozen=True)
class Plan:
    """What stays and what goes, newest first."""

    kept: tuple[Backup, ...]
    removed: tuple[Backup, ...]


def parse_keep(text: str) -> Keep:
    """`7d,4w,12m` as a Keep. A part can be left out, but not all of them."""
    counts: dict[str, int] = {}
    for part in text.split(","):
        match: re.Match[str] | None = KEEP_PART.fullmatch(part.strip())
        if match is None or match[2] in counts:
            raise ValueError(f"{text!r} is not a list like 7d,4w,12m")
        counts[match[2]] = int(match[1])
    keep: Keep = Keep(days=counts.get("d", 0), weeks=counts.get("w", 0), months=counts.get("m", 0))
    if keep == Keep():
        raise ValueError(f"{text!r} keeps nothing")
    return keep


def _day(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d")


def _week(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02}"


def _month(moment: datetime) -> str:
    return moment.strftime("%Y-%m")


def plan_retention(backups: Iterable[Backup], keep: Keep) -> Plan:
    """Decide for backups of one name. Days, weeks (Monday to Sunday) and months are in UTC.

    The newest backup of each of the last `days` days that have one is kept. Then the newest of each of the next
    `weeks` weeks that no kept backup is in, and the newest of each of the next `months` months after that, so each
    step reaches further back than the one before it. Everything from the 24 hours before the newest backup stays
    too: a copy taken by hand right before a mistake is not pushed out by the next scheduled one.
    """
    if keep.days < 0 or keep.weeks < 0 or keep.months < 0 or keep == Keep():
        raise ValueError("keep at least one day, week or month")
    ordered: list[Backup] = sorted(backups, key=lambda backup: backup.taken_at, reverse=True)
    if len({backup.name for backup in ordered}) > 1:
        raise ValueError("these are backups of more than one name")
    kept: set[Path] = set()
    steps: tuple[tuple[int, Callable[[datetime], str]], ...] = (
        (keep.days, _day),
        (keep.weeks, _week),
        (keep.months, _month),
    )
    for count, period_of in steps:
        covered: set[str] = {period_of(backup.taken_at) for backup in ordered if backup.path in kept}
        added: int = 0
        for backup in ordered:
            if added == count:
                break
            if period_of(backup.taken_at) not in covered:
                covered.add(period_of(backup.taken_at))
                kept.add(backup.path)
                added += 1
    if ordered:
        kept.update(backup.path for backup in ordered if ordered[0].taken_at - backup.taken_at <= RECENT)
    return Plan(
        kept=tuple(backup for backup in ordered if backup.path in kept),
        removed=tuple(backup for backup in ordered if backup.path not in kept),
    )


def prune(folder: Path, keep: Keep, *, name: str | None = None, dry_run: bool = False) -> Plan:
    """Remove the backups that `plan_retention` lets go, each name in the folder on its own.

    Raises BackupError when the folder has no backups. With `dry_run` nothing is removed.
    """
    found: tuple[Backup, ...] = list_backups(folder, name) if folder.is_dir() else ()
    if not found:
        raise BackupError(f"{folder} has no backups" + (f" of {name}" if name else ""))
    plans: list[Plan] = [
        plan_retention([backup for backup in found if backup.name == each], keep)
        for each in sorted({backup.name for backup in found})
    ]
    plan: Plan = Plan(
        kept=tuple(backup for each in plans for backup in each.kept),
        removed=tuple(backup for each in plans for backup in each.removed),
    )
    if not dry_run:
        for backup in plan.removed:
            backup.path.unlink(missing_ok=True)
            backup.checksum_path.unlink(missing_ok=True)
    return plan
