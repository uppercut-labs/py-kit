# uppercut-sqlite-schema-ladder

Brings an app's own SQLite file up to the newest schema when the app opens it. The version is SQLite's `PRAGMA user_version`. All pending steps run in one transaction, so the file ends up at the newest version or exactly as it was. A file from a newer build, or from another app, is refused and not changed.

```sh
pip install uppercut-sqlite-schema-ladder
```

macOS, Linux and Windows, Python 3.10 or later, for the standard `sqlite3`. No dependencies. The same rule for TypeScript is in [`@uppercut-labs/sqlite-schema-ladder`](https://github.com/uppercut-labs/js-kit/tree/main/packages/sqlite-schema-ladder), and both pass the same cases.

## Use

```python
import sqlite3
from uppercut_sqlite_schema_ladder import Ladder, climb_schema

LADDER = Ladder(
    [
        "create table notes (id integer primary key, title text not null)",
        "alter table notes add column body text not null default ''",
    ],
    application_id=1195724359,
)

connection = sqlite3.connect("notes.sqlite")
print(climb_schema(connection, LADDER))  # Climb(before=0, after=2)
```

To make a backup before a file changes, ask first:

```python
if inspect_schema(connection, LADDER).kind == "behind":
    connection.execute("vacuum into 'notes.before.sqlite'")
climb_schema(connection, LADDER)
```

## Exports

| Name | What it is |
| --- | --- |
| `climb_schema(connection, ladder)` | Runs the pending steps. Answers the version before and after |
| `inspect_schema(connection, ladder)` | `fresh`, `current` or `behind`, with the version. Changes nothing |
| `SchemaError` | Has a `code`: see below |

A `Ladder` has:

| Field | What it is |
| --- | --- |
| `steps` | The changes in order. Each is SQL, or a function that gets the connection. A step's place is its version. Only add at the end: a released step is never edited, moved or taken out |
| `application_id` | Optional. A number that marks the file as this app's, kept in `PRAGMA application_id` |
| `recognize` | Optional. A function for files from before this package. It is asked about a file that has tables and no mark, and answers the version its schema really is at, or `None` when it is not this app's file |

| Code | When | The file |
| --- | --- | --- |
| `newer` | Its version is higher than the ladder | Not touched |
| `not-ours` | It has another app's mark, or tables that nothing accounts for | Not touched |
| `step-failed` | A step gave an error, or ended the transaction | As it was, unless the step itself committed |
| `broken-references` | The steps left a table with more rows that point at nothing than it had | As it was |
| `bad-ladder` | The ladder has no steps or a mark SQLite cannot keep | Not touched |

## Rules it keeps

- The version is read again after the write lock is taken. When two processes open the same old file, one climbs and the other finds it done.
- A process that is killed in a step leaves the old file, and the next start climbs it.
- Foreign keys are off while the steps run, because `drop table` would otherwise fail, or delete the rows that point at the table with `on delete cascade`. All references are checked before the commit, and the connection gets its setting back. A row that already pointed at nothing before the climb does not stop it and is not repaired.
- A file with an `application_id` of its own is never taken over, whatever `recognize` answers.
- An app with no `application_id` trusts any version above 0 that it knows. Set one in a new app.
- An app that adds an `application_id` later needs `recognize` for its older files, or it will refuse them.

## Limits

- It cannot see that a released step was edited. Test each older version as below, and keep released steps as they are.
- It does not wait for a lock by itself. Set a busy timeout on the connection when two processes may open the file.
- Set `journal_mode` after climbing, so that a refused file keeps its own.
- It does not go down again. An older build refuses the file.
- A `delete` in a step does not cascade, because foreign keys are off. The step deletes the rows that point there itself.
- The connection must have no transaction open. `autocommit=False` (Python 3.12) always has one.

## Test your own ladder

A file at version 2 is what the first two steps make, so every older version can be tested without keeping old files:

```python
for version in range(1, len(LADDER.steps)):
    old = sqlite3.connect(":memory:")
    climb_schema(old, Ladder(LADDER.steps[:version], LADDER.application_id))
    old.execute("insert into notes (title) values ('kept')")
    old.commit()
    climb_schema(old, LADDER)
```

## License

MIT
