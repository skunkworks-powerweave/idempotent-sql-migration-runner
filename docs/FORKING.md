# Forking this into your project

There is no domain code to strip — you supply your migrations directory, your tracking-table name, and (optionally) your database adapter.

## 1. Lay out your migrations

```
db/
  migrations/
    000_migration_tracking.sql   # optional: drop the bundled template here; it sorts first
    001_create_widgets.sql
    002_create_orders.sql
  policies/                       # (optional) idempotent CREATE OR REPLACE files
    001_row_security.sql
```

Files apply in lexicographic order within each directory. Zero-pad your numeric prefixes (`001`, `002`, ... `010`) so the lexical sort matches numeric order.

## 2. Wire the runner

```python
# your_app/migrate.py
from pathlib import Path
from sql_migration_runner import MigrationRunner
from sql_migration_runner.psycopg_adapter import PsycopgConnection

DIRS = [
    (Path("db/migrations"), "migrations"),
    (Path("db/policies"), "policies"),
]

def migrate(dsn: str, *, dry_run: bool = False) -> int:
    files = MigrationRunner.gather_files(DIRS)
    with PsycopgConnection(dsn) as conn:
        runner = MigrationRunner(
            conn,
            tracking_table="schema_migrations",  # YOUR table
            idempotent_dirs={"policies"},        # CREATE OR REPLACE dirs
        )
        report = runner.run(files, dry_run=dry_run)
    print(report.counts)
    if not report.ok:
        print("STOPPED on", report.stopped_on.path.name, "->", report.stopped_on.status)
        return 2
    return 0
```

Multi-statement migration files (functions, `DO` blocks, several `CREATE`s) need session semantics — open the connection in manual-commit mode (psycopg's default) and prefer a direct session connection over a transaction-mode pooler.

## 3. Test it offline

The whole engine runs without a database using the in-memory adapter:

```python
from sql_migration_runner import MigrationRunner, InMemoryConnection

conn = InMemoryConnection()                       # or InMemoryConnection(fail_on={...})
runner = MigrationRunner(conn)
report = runner.run(MigrationRunner.gather_files([(Path("db/migrations"), "migrations")]))
assert report.ok
assert conn.applied_filenames() == ["001_create_widgets.sql", "002_create_orders.sql"]
```

## 4. Adopt tracking on an existing database (back-fill)

If the schema already exists and you're adopting the runner after the fact, record the existing files as applied **without** re-running their DDL:

```python
runner.mark_applied(MigrationRunner.gather_files(DIRS))
```

Subsequent runs will skip them (checksums match) and only apply genuinely new files.

## 5. Bring your own adapter (optional)

Anything with `execute(sql, params=None)` / `fetchone()` / `commit()` / `rollback()` works — SQLite, a mock, an async driver behind a sync shim. Implement those four methods and pass the object to `MigrationRunner(...)`.

## What NOT to change

- **The checksum semantics.** A successfully-applied file's checksum must never be "fixed up" silently — that's the immutability guarantee. Add a new forward migration instead of editing a shipped one.
- **The same-transaction record.** Keep the tracking-row insert inside the body's transaction (`_record_in_txn` + a single `commit`). Splitting them re-introduces the "applied but not recorded" window.
- **The halt-on-failure.** Don't make the loop continue past a failed/aborted file — later files may depend on it, and continuing destroys the clean-resume property.
