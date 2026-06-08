# Architecture

`idempotent-sql-migration-runner` is a small, dependency-free core (the runner + an in-memory adapter) plus one optional, degrade-open adapter (psycopg). All database I/O goes through a single injectable `Connection` contract, so the interesting logic — ordering, checksums, skip, drift-abort, resume — is pure and testable offline.

## Module map

| Module | Responsibility |
|--------|----------------|
| `sql_migration_runner/runner.py` | `MigrationRunner` (the engine), `RunReport` / `FileResult` (structured outcomes), the `Connection` contract base, `sha256_text`, and `tracking_table_template_path()`. The table name and the set of "idempotent" source dirs are constructor parameters; no domain anywhere. |
| `sql_migration_runner/memory.py` | `InMemoryConnection` — a transaction-aware fake that recognises exactly the three statements the runner emits (create-tracking / select-prior / upsert-tracking) and treats everything else as a migration body. Supports `fail_on` to simulate a mid-run failure for resume tests. |
| `sql_migration_runner/psycopg_adapter.py` | Optional `PsycopgConnection` wrapping a live psycopg v3 connection to the same `Connection` contract. Guarded by `try/except import`; using it without psycopg raises a clear `PsycopgUnavailable`. |
| `sql_migration_runner/templates/000_migration_tracking.sql` | The bundled tracking-table DDL, shipped as a file you can drop into your migrations dir (sorts first under the glob). |
| `sql_migration_runner/__init__.py` | Re-exports the public API and `__version__`. |

## Data flow

```
gather_files([(dir, label), ...])  ──► [(path, source_dir), ...]   (lexical order)
                                          │
run(files):                               │
  ensure_tracking()  ── CREATE TABLE IF NOT EXISTS <tracking_table>
                                          │
  for (path, source_dir):                 ▼
      sql = path.read_text()              apply_one(path, source_dir)
      checksum = sha256(sql)                  │
      prior = SELECT checksum, success ───────┤
                                              │
        prior.success & checksum == prior  ─► SKIPPED
        prior.success & checksum != prior  ─► CHANGED-ABORT   (immutable dir)  ─► HALT
        (else)                             ─► EXECUTE body
                                              │   + record tracking row IN THE SAME TXN
                                              │   commit()
                                              ▼
                                            APPLIED  ── or, on exception ──►
                                              rollback(); record success=FALSE; FAILED ─► HALT
```

`run` halts on the first `failed` / `changed-abort` / `read-error` (recording it in `report.stopped_on`) so a re-run resumes from the offending file.

## Seams (injection points)

| Seam | How to use it |
|------|----------------|
| **Database connection** | Pass any object with `execute(sql, params=None)` / `fetchone()` / `commit()` / `rollback()`. Use `InMemoryConnection` in tests, `PsycopgConnection` in production, or write your own (SQLite, asyncpg-over-a-sync-shim, a mock). |
| **Tracking-table name** | `MigrationRunner(conn, tracking_table="my_app_migrations")`. The DDL, the prior-read, and the upsert all use this name. |
| **Which dirs are re-appliable** | `MigrationRunner(conn, idempotent_dirs={"policies", "retention"})` — files from these dirs use `CREATE OR REPLACE` / `IF NOT EXISTS`, so a changed checksum is a legitimate re-apply, not a drift abort. Everything else is immutable. |
| **File discovery / ordering** | `gather_files([(dir, label), ...])` sorts each dir lexicographically and visits dirs in the order given. Pass your own `(path, source_dir)` list to control ordering completely. |
| **Failure injection (tests)** | `InMemoryConnection(fail_on={body_sql_or_its_sha256})` raises when that body is executed, exercising the failure-record + resume path. |
| Runtime dependencies | **None** for the core. `psycopg` only for the optional live adapter. |

## Design invariants

- **Immutable by checksum** — a successfully-applied file whose bytes later change triggers a loud abort, never a silent re-run. Only a *previously-failed* file (`success=FALSE`) may be edited and re-applied (that's how you fix an authoring bug).
- **Atomic record** — on success, the tracking row is written in the *same transaction* as the migration body, then committed together. "Applied" and "recorded" cannot diverge.
- **Resume on halt** — the first failure/drift/read-error stops the run; nothing after it executes, so the database is never left in an unknown partial state and a re-run continues from the failed file.
- **Domain-neutral** — no migration filename, table name, or business term is hard-coded; the tracking table, the idempotent-dir set, and the file list are all caller-supplied.
