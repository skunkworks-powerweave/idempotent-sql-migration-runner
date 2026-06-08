# API reference

```python
from sql_migration_runner import (
    MigrationRunner, RunReport, FileResult, Connection,
    sha256_text, tracking_table_template_path,
    InMemoryConnection, MigrationBodyError,
    APPLIED, SKIPPED, DRY_RUN, CHANGED_ABORT, FAILED, READ_ERROR, HALTING_STATUSES,
)
from sql_migration_runner.psycopg_adapter import PsycopgConnection, psycopg_available, PsycopgUnavailable
```

## Status constants

| Constant | Value | Meaning |
|----------|-------|---------|
| `APPLIED` | `"applied"` | File executed and recorded. |
| `SKIPPED` | `"skipped"` | Already applied with a matching checksum. |
| `DRY_RUN` | `"dry-run"` | Would apply (no execution). |
| `CHANGED_ABORT` | `"changed-abort"` | An applied immutable file's bytes changed → halt. |
| `FAILED` | `"failed"` | The body raised → recorded `success=FALSE`, halt. |
| `READ_ERROR` | `"read-error"` | The file couldn't be read → halt. |
| `HALTING_STATUSES` | `(FAILED, CHANGED_ABORT, READ_ERROR)` | Statuses that stop a run. |

## `MigrationRunner(connection, *, tracking_table="schema_migrations", idempotent_dirs=())`

The engine. `connection` is any `Connection`-shaped adapter. `tracking_table` is the table that records applied files. `idempotent_dirs` is the set of source-dir labels whose files are safe to re-apply (a changed checksum there re-applies instead of aborting).

| Method | Returns | Description |
|--------|---------|-------------|
| `gather_files(dirs)` *(staticmethod)* | `list[(Path, str)]` | `dirs` is an iterable of `(directory, source_dir_label)`. Sorts each dir's `*.sql` lexicographically; visits dirs in order; skips missing dirs. |
| `ensure_tracking()` | `None` | `CREATE TABLE IF NOT EXISTS <tracking_table>` then commit. Idempotent. |
| `apply_one(path, source_dir, *, dry_run=False)` | `FileResult` | Apply (or skip/abort) one file. Records the tracking row in the body's transaction on success; records `success=FALSE` on failure. |
| `run(files, *, dry_run=False)` | `RunReport` | `ensure_tracking()` then `apply_one` over each `(path, source_dir)`. Halts on the first halting status. |
| `mark_applied(files)` | `int` | Record files as applied **without** running their DDL (live back-fill). Returns the count. |

## `RunReport`

| Member | Type | Description |
|--------|------|-------------|
| `results` | `list[FileResult]` | One per file processed (up to the halt point). |
| `counts` | `dict[str, int]` | Count per status. |
| `stopped_on` | `FileResult \| None` | The file that halted the run, or `None` if it completed. |
| `ok` | `bool` *(property)* | `stopped_on is None`. |

## `FileResult`

Frozen dataclass: `path: Path`, `source_dir: str`, `status: str`, `message: str`, `checksum: str = ""`.

## `Connection`

Documentation-only base class for the injectable adapter. You do **not** need to subclass it — adapters are duck-typed. Required methods:

- `execute(sql: str, params: tuple | None = None) -> None`
- `fetchone() -> tuple | None`
- `commit() -> None`
- `rollback() -> None`

## `InMemoryConnection(fail_on=set())`

A transaction-aware fake satisfying `Connection`, for offline tests. Recognises only the three statements the runner emits (create-tracking / select-prior / upsert-tracking by their signatures) and treats everything else as a migration body. If a body's raw SQL **or** its SHA-256 is in `fail_on`, `execute` raises `MigrationBodyError`.

| Member | Description |
|--------|-------------|
| `applied_filenames()` | Filenames recorded with `success=True`. |
| `recorded(filename)` | The recorded row (or `None`) — has `.checksum_sha256`, `.success`, `.duration_ms`, `.source_dir`, `.error_text`. |
| `applied_bodies` | List of migration-body SQL strings actually executed and committed. |
| `table_exists` | Whether the tracking table was bootstrapped. |
| `fail_on` | The mutable failure-injection set (clear it to simulate "operator fixed the cause"). |

## `sha256_text(text) -> str`

SHA-256 hex digest of `text` (UTF-8) — the checksum used for every file.

## `tracking_table_template_path() -> Path`

Path to the bundled `000_migration_tracking.sql` DDL template.

## `psycopg_adapter`

| Symbol | Description |
|--------|-------------|
| `PsycopgConnection(dsn=None, *, connection=None, connect_timeout=30)` | `Connection` over a psycopg v3 connection. Pass a `dsn` (opens + owns the connection) **or** an already-open `connection` (won't close it). Context-manager (`with ... as conn:`). |
| `psycopg_available() -> bool` | Whether `psycopg` imported successfully. |
| `PsycopgUnavailable` | Raised if you construct `PsycopgConnection` without psycopg installed. Install: `pip install "idempotent-sql-migration-runner[psycopg]"`. |
