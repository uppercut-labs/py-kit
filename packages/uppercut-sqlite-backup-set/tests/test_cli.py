from __future__ import annotations

from pathlib import Path

import pytest

from uppercut_sqlite_backup_set.cli import main

from .conftest import log_length, make_database


def test_a_whole_round(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    database: str = str(make_database(tmp_path / "app.db"))
    folder: str = str(tmp_path / "backups")
    second: str = str(tmp_path / "second")
    assert main(["take", database, folder, "--name", "shop"]) == 0
    taken: str = capsys.readouterr().out.strip()
    assert Path(taken).name.startswith("shop-")
    assert main(["copy", folder, second]) == 0
    assert capsys.readouterr().out == f"copied {Path(taken).name}\ncopied 1, already there 0\n"
    assert main(["verify", second, "--max-age", "1"]) == 0
    assert capsys.readouterr().out == f"1 good, the newest is {Path(taken).name}\n"
    assert main(["prune", folder, "--keep", "7d,4w,12m", "--dry-run"]) == 0
    assert capsys.readouterr().out == "would keep 1, would remove 0\n"
    copy: str = str(Path(second) / Path(taken).name)
    assert main(["restore", copy, database]) == 1
    assert "nothing was restored" in capsys.readouterr().err
    assert main(["restore", copy, database, "--replace"]) == 0
    assert f"restored {database}; the old one is {database}.replaced-" in capsys.readouterr().out
    assert log_length(Path(database)) == 200


def test_a_failure_is_one_line_on_standard_error_and_exit_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["take", str(tmp_path / "none.db"), str(tmp_path)]) == 1
    assert capsys.readouterr().err == f"sqlite-backup-set: {tmp_path / 'none.db'} does not exist\n"
    assert main(["verify", str(tmp_path)]) == 1
    assert capsys.readouterr().err == f"sqlite-backup-set: {tmp_path} has no backups\n"


@pytest.mark.parametrize("arguments", [[], ["prune", "x"], ["prune", "x", "--keep", "7"], ["take", "x"]])
def test_wrong_arguments_are_exit_code_2(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(arguments)
    assert caught.value.code == 2
