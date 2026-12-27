# uppercut-sqlite-backup-set

Back up a SQLite database while programs are using it. It takes a checked copy with a checksum, copies it to a second place and checks it there, keeps daily, weekly and monthly backups, and puts one back when you need it.

macOS, Linux and Windows, Python 3.9 or later, standard library only. It runs with the `python3` that comes with macOS.

```sh
pip install uppercut-sqlite-backup-set
```

## Use

One nightly job, where each step runs only when the one before it worked:

```console
$ sqlite-backup-set take data/shop.db backups
backups/shop-20261226T203310Z.db

$ sqlite-backup-set copy backups drive:shop-backups
copied shop-20261226T203310Z.db
copied 1, already there 1

$ sqlite-backup-set prune backups --keep 7d,4w,12m
kept 2, removed 0
```

Now and then, and before you trust it:

```console
$ sqlite-backup-set verify backups --max-age 26
2 good, the newest is shop-20261226T203310Z.db
```

When you need one back, stop the program that uses the database first:

```console
$ sqlite-backup-set restore backups/shop-20261226T203309Z.db data/shop.db
sqlite-backup-set: data already has shop.db, shop.db-wal, shop.db-shm; nothing was restored

$ sqlite-backup-set restore backups/shop-20261226T203309Z.db data/shop.db --replace
restored data/shop.db; the old one is data/shop.db.replaced-20261226T203310548472Z
```

From Python:

```python
from datetime import timedelta
from pathlib import Path

from uppercut_sqlite_backup_set import Keep, copy_backups, prune, take, verify_folder

folder: Path = Path("backups")
take(Path("data/shop.db"), folder)
copy_backups(folder, "drive:shop-backups")
prune(folder, Keep(days=7, weeks=4, months=12))
verify_folder(folder, max_age=timedelta(hours=26))
```

## Commands

| Command | What it does |
| --- | --- |
| `take DATABASE FOLDER` | Copy the database into the folder. `--name` replaces the file name in the backup's name, `--wait SECONDS` (60) is how long to wait for a locked database |
| `copy FOLDER DESTINATION` | Copy every backup that the second place does not have, or has damaged, and check each one there. The destination is a folder, or an [rclone](https://rclone.org) remote. `--rclone` is the program's path |
| `verify FOLDER` | Check every backup. `--max-age HOURS` also fails when the newest one is older |
| `prune FOLDER --keep 7d,4w,12m` | Remove what is not worth keeping. `--dry-run` only says so |
| `restore BACKUP DATABASE` | Verify the backup and put a copy in place. `--replace` allows an existing database |

`copy`, `verify` and `prune` look at every name in the folder, each on its own, or at one with `--name`.

Exit codes: 0 done, 1 it could not be done or a check failed, 2 wrong arguments. Errors are one line on standard error.

In Python the same things are `take`, `copy_backups`, `verify` and `verify_folder`, `prune` and `restore`, with `list_backups`, `plan_retention` and `parse_keep` beside them. They raise `BackupError`.

## Rules it keeps

- The copy is made with SQLite's own online backup, so changes that are still in the `-wal` file are in it, and a program that writes all the time cannot tear it or hold it up for ever.
- The copy has to pass `PRAGMA integrity_check` and have at least one table before it counts. A missing or empty database is an error, never an empty backup.
- A backup is one file, `NAME-20261226T031500Z.db` in UTC, and `NAME-20261226T031500Z.db.sha256`, which `shasum -a 256 -c` can check. It gets its name last and in one step, so a file with that name is always complete. Its permissions are the database's, also in a second folder and after a restore, and nobody but its owner can read it while it is written. On Windows they are those of the folder.
- A run stopped with Ctrl+C, SIGTERM or, on Windows, Ctrl+Break cleans up after itself. What a killed one leaves is removed by a later `take`, after a day.
- Nothing to check is a failure: `verify`, `copy` and `prune` fail on a folder with no backups.
- `copy` checks each backup against its own checksum first, so a damaged one never replaces a good copy. At the second place it compares hashes, or reads the file back when the remote has none. It never deletes anything there.
- `prune` keeps the newest backup of each of the last days that have one, then of the weeks before those, then of the months before those. Many backups in one day count as one day. Everything from the 24 hours before the newest one stays, so a copy you took right before a mistake is not pushed out by the next scheduled one.
- `restore` never deletes: it renames the old database together with its `-wal`, `-shm` and `-journal` files. A leftover `-wal` file would otherwise be applied to the restored database.

## Limits

- One database at a time. Other files that belong with it need their own copy.
- Backups are not compressed or encrypted.
- `restore` cannot tell whether a program still has the old database open. Stop it first.
- A database in WAL mode can only be read when its `-shm` file is there or its folder can be written to. That is SQLite's rule for read-only access. Reading it while nobody else has it open leaves an empty `-wal` and a `-shm` file beside it, which do no harm.
- `verify` of a database that has `CHECK` constraints needs room in the temporary folder for a copy: SQLite leaves those out of its check when it cannot write to the file, and a backup is never opened for writing.
- `copy` lists the hashes of the whole remote folder each time. On an rclone remote without hashes it reads every backup back, which is slow for large ones.

## License

MIT
