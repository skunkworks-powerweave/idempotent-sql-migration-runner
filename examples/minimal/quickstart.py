"""Minimal, runnable example — no real database required.

    python examples/minimal/quickstart.py

Demonstrates the four invariants against the bundled in-memory connection:
  1) apply pending migrations in lexical order,
  2) re-run skips already-applied files (checksum matches),
  3) editing an applied migration aborts loudly (drift),
  4) a mid-run failure halts so a later re-run resumes from the failed file.
"""
import tempfile
from pathlib import Path

from sql_migration_runner import (
    APPLIED,
    CHANGED_ABORT,
    FAILED,
    InMemoryConnection,
    MigrationRunner,
    SKIPPED,
)


def _write(d: Path, name: str, body: str) -> None:
    (d / name).write_text(body, encoding="utf-8")


with tempfile.TemporaryDirectory() as tmp:
    migrations = Path(tmp) / "migrations"
    migrations.mkdir()
    _write(migrations, "001_create_widgets.sql", "CREATE TABLE widgets (id int);")
    _write(migrations, "002_create_orders.sql", "CREATE TABLE orders (id int);")
    _write(migrations, "003_add_index.sql", "CREATE INDEX ix_widgets ON widgets (id);")

    conn = InMemoryConnection()
    runner = MigrationRunner(conn)  # default tracking_table='schema_migrations'
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    # 1) Apply pending in order.
    report = runner.run(files)
    print("applied in order:", [r.path.name for r in report.results if r.status == APPLIED])
    print("counts:", report.counts)

    # 2) Re-run: everything skips (checksum matches).
    report2 = runner.run(files)
    print("re-run skipped:", report2.counts[SKIPPED], "applied:", report2.counts[APPLIED])

    # 3) Edit an applied migration -> drift abort.
    _write(migrations, "002_create_orders.sql", "CREATE TABLE orders (id bigint);")
    report3 = runner.run(MigrationRunner.gather_files([(migrations, "migrations")]))
    print("drift abort on:", report3.stopped_on.path.name, "=>", report3.stopped_on.status == CHANGED_ABORT)

    # 4) A fresh DB where 002 fails mid-run, then resumes.
    conn2 = InMemoryConnection(fail_on={"CREATE TABLE orders (id int);"})
    runner2 = MigrationRunner(conn2)
    # Restore 002 to its original body for the resume demo.
    _write(migrations, "002_create_orders.sql", "CREATE TABLE orders (id int);")
    files = MigrationRunner.gather_files([(migrations, "migrations")])
    r1 = runner2.run(files)
    print("halted on:", r1.stopped_on.path.name, "status:", r1.stopped_on.status == FAILED)
    print("applied before failure:", conn2.applied_filenames())

    conn2.fail_on.clear()  # operator fixes the cause
    r2 = runner2.run(files)
    print("after resume:", conn2.applied_filenames(), "ok:", r2.ok)
