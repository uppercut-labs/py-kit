from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final

import pytest

from uppercut_sqlite_backup_set import Backup, BackupError, Keep, Plan, parse_keep, plan_retention, prune

from .conftest import files_in, make_backup


def nightly(count: int, newest: datetime) -> list[Backup]:
    moments: list[datetime] = [newest - timedelta(days=age) for age in range(count)]
    return [Backup(path=Path(f"app-{moment:%Y%m%dT%H%M%SZ}.db"), name="app", taken_at=moment) for moment in moments]


def days_kept(plan: Plan) -> list[str]:
    return [f"{backup.taken_at:%Y-%m-%d}" for backup in plan.kept]


NEWEST: Final[datetime] = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)  # a Saturday


def test_days_then_weeks_then_months_each_reach_further_back() -> None:
    plan: Plan = plan_retention(nightly(400, NEWEST), Keep(days=7, weeks=4, months=3))
    assert days_kept(plan) == [
        *(f"2026-12-{day}" for day in (26, 25, 24, 23, 22, 21, 20)),
        *("2026-12-13", "2026-12-06", "2026-11-29", "2026-11-22"),
        *("2026-10-31", "2026-09-30", "2026-08-31"),
    ]
    assert len(plan.kept) + len(plan.removed) == 400


def test_running_it_every_night_keeps_the_same_reach() -> None:
    kept: list[Backup] = []
    for age in range(400, -1, -1):
        moment: datetime = NEWEST - timedelta(days=age)
        kept.append(Backup(path=Path(f"{moment:%Y%m%d}"), name="app", taken_at=moment))
        kept = list(plan_retention(kept, Keep(days=7, weeks=4, months=6)).kept)
    assert len(kept) == 17
    assert NEWEST - kept[-1].taken_at > timedelta(days=180)


def test_many_backups_in_one_day_do_not_push_out_the_other_days() -> None:
    backups: list[Backup] = nightly(10, NEWEST)
    by_hand: list[Backup] = [
        Backup(path=Path(f"hand-{hours}"), name="app", taken_at=NEWEST - timedelta(days=3, hours=hours))
        for hours in range(1, 9)
    ]
    plan: Plan = plan_retention([*backups, *by_hand], Keep(days=7))
    assert days_kept(plan) == [f"2026-12-{day}" for day in (26, 25, 24, 23, 22, 21, 20)]
    assert not set(by_hand) & set(plan.kept)


def test_everything_from_the_last_24_hours_stays() -> None:
    before_a_mistake: Backup = Backup(path=Path("hand"), name="app", taken_at=NEWEST - timedelta(minutes=30))
    plan: Plan = plan_retention([*nightly(3, NEWEST), before_a_mistake], Keep(days=1))
    assert before_a_mistake in plan.kept
    assert days_kept(plan) == ["2026-12-26", "2026-12-26", "2026-12-25"]


def test_weeks_follow_the_iso_year() -> None:
    newest: datetime = datetime(2027, 1, 3, tzinfo=timezone.utc)
    plan: Plan = plan_retention(nightly(20, newest), Keep(weeks=2))
    assert days_kept(plan) == ["2027-01-03", "2027-01-02", "2026-12-27"]


@pytest.mark.parametrize("text", ["7d", "7d,4w", "4w, 12m", "1m"])
def test_parse_keep(text: str) -> None:
    assert parse_keep(text) != Keep()


@pytest.mark.parametrize("text", ["", "7", "0d", "0d,0w", "7d,7d", "7y", "-1d", "7d,"])
def test_parse_keep_refuses(text: str) -> None:
    with pytest.raises(ValueError):
        parse_keep(text)


def test_keeping_nothing_is_refused() -> None:
    for keep in (Keep(), Keep(days=-1, weeks=1)):
        with pytest.raises(ValueError):
            plan_retention(nightly(3, NEWEST), keep)


def test_prune_removes_files_with_their_checksums_and_treats_each_name_on_its_own(tmp_path: Path) -> None:
    kept: list[Backup] = [make_backup(tmp_path, NEWEST), make_backup(tmp_path, NEWEST - timedelta(days=90), "old-app")]
    gone: Backup = make_backup(tmp_path, NEWEST - timedelta(days=5))
    (tmp_path / "notes.txt").touch()
    (tmp_path / "app.db").touch()
    before: set[str] = files_in(tmp_path)
    assert prune(tmp_path, Keep(days=1), dry_run=True).removed == (gone,)
    assert files_in(tmp_path) == before
    assert prune(tmp_path, Keep(days=1)).removed == (gone,)
    assert before - files_in(tmp_path) == {gone.path.name, gone.checksum_path.name}
    assert set(prune(tmp_path, Keep(days=1)).kept) == set(kept)


def test_prune_of_a_folder_with_no_backups_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="has no backups"):
        prune(tmp_path, Keep(days=1))
    with pytest.raises(BackupError, match="has no backups"):
        prune(tmp_path / "missing", Keep(days=1))
