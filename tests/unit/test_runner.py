"""Unit tests for the migration runner against the in-memory fake adapter.

Covers the four invariants that ARE the product:
  - applies pending migrations in lexical order,
  - skips an already-applied file with a matching checksum,
  - ABORTS on a checksum mismatch (drift) for an immutable dir,
  - resumes from the first unapplied file after a simulated mid-run failure.
"""

from pathlib import Path

import pytest

from sql_migration_runner import (
    APPLIED,
    CHANGED_ABORT,
    FAILED,
    InMemoryConnection,
    MigrationRunner,
    SKIPPED,
    sha256_text,
)


def _write(dir_: Path, name: str, body: str) -> Path:
    p = dir_ / name
    p.write_text(body, encoding="utf-8")
    return p


@pytest.fixture()
def migrations(tmp_path: Path):
    d = tmp_path / "migrations"
    d.mkdir()
    _write(d, "002_b.sql", "CREATE TABLE b (id int);")
    _write(d, "001_a.sql", "CREATE TABLE a (id int);")
    _write(d, "003_c.sql", "CREATE TABLE c (id int);")
    return d


def test_gather_files_sorts_lexicographically(migrations: Path):
    files = MigrationRunner.gather_files([(migrations, "migrations")])
    assert [p.name for p, _ in files] == ["001_a.sql", "002_b.sql", "003_c.sql"]


def test_applies_pending_in_order(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    report = runner.run(files)

    assert report.ok
    assert report.counts[APPLIED] == 3
    # Bodies applied in lexical order, one per migration.
    assert conn.applied_bodies == [
        "CREATE TABLE a (id int);",
        "CREATE TABLE b (id int);",
        "CREATE TABLE c (id int);",
    ]
    assert conn.applied_filenames() == ["001_a.sql", "002_b.sql", "003_c.sql"]
    # The tracking table got bootstrapped.
    assert conn.table_exists


def test_record_stores_correct_checksum(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    runner.run(MigrationRunner.gather_files([(migrations, "migrations")]))

    row = conn.recorded("001_a.sql")
    assert row is not None
    assert row.checksum_sha256 == sha256_text("CREATE TABLE a (id int);")
    assert row.success is True
    assert row.source_dir == "migrations"


def test_skips_already_applied_matching_checksum(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    runner.run(files)  # first apply
    bodies_after_first = list(conn.applied_bodies)

    report2 = runner.run(files)  # second run — all should skip

    assert report2.ok
    assert report2.counts[SKIPPED] == 3
    assert report2.counts[APPLIED] == 0
    # No body re-executed on the second run.
    assert conn.applied_bodies == bodies_after_first


def test_aborts_on_checksum_drift(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)

    runner.run(MigrationRunner.gather_files([(migrations, "migrations")]))

    # Someone edits an already-applied migration.
    (migrations / "002_b.sql").write_text("CREATE TABLE b (id bigint);", encoding="utf-8")
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    report = runner.run(files)

    assert not report.ok
    assert report.stopped_on is not None
    assert report.stopped_on.status == CHANGED_ABORT
    assert report.stopped_on.path.name == "002_b.sql"
    # Halted on the drift: 001 skipped, then aborted on 002 before reaching 003.
    assert report.counts[SKIPPED] == 1
    assert report.counts[CHANGED_ABORT] == 1
    # The edited body was NOT applied.
    assert "CREATE TABLE b (id bigint);" not in conn.applied_bodies


def test_idempotent_dir_reapplies_on_changed_checksum(tmp_path: Path):
    # A dir flagged idempotent (CREATE OR REPLACE) re-applies instead of aborting.
    policies = tmp_path / "policies"
    policies.mkdir()
    _write(policies, "001_view.sql", "CREATE OR REPLACE VIEW v AS SELECT 1;")

    conn = InMemoryConnection()
    runner = MigrationRunner(conn, idempotent_dirs={"policies"})

    runner.run(MigrationRunner.gather_files([(policies, "policies")]))
    _write(policies, "001_view.sql", "CREATE OR REPLACE VIEW v AS SELECT 2;")
    report = runner.run(MigrationRunner.gather_files([(policies, "policies")]))

    assert report.ok
    assert report.counts[APPLIED] == 1  # re-applied, not aborted
    assert "CREATE OR REPLACE VIEW v AS SELECT 2;" in conn.applied_bodies


def test_resumes_from_first_unapplied_after_failure(migrations: Path):
    # Simulate 002 failing on the first run.
    failing_body = "CREATE TABLE b (id int);"
    conn = InMemoryConnection(fail_on={failing_body})
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    report1 = runner.run(files)

    # 001 applied, 002 failed, run halted before 003.
    assert not report1.ok
    assert report1.stopped_on.status == FAILED
    assert report1.stopped_on.path.name == "002_b.sql"
    assert conn.applied_filenames() == ["001_a.sql"]
    # A failed-row was recorded for resume.
    failed_row = conn.recorded("002_b.sql")
    assert failed_row is not None
    assert failed_row.success is False
    assert "MigrationBodyError" in (failed_row.error_text or "")

    # Operator fixes the environment; the body now succeeds. Resume = re-run.
    conn.fail_on.clear()
    report2 = runner.run(files)

    assert report2.ok
    # 001 skipped (already applied), 002 + 003 applied this time.
    assert report2.counts[SKIPPED] == 1
    assert report2.counts[APPLIED] == 2
    assert conn.applied_filenames() == ["001_a.sql", "002_b.sql", "003_c.sql"]


def test_failed_migration_is_not_immutable(migrations: Path):
    # A previously-FAILED migration may be edited and re-applied (fix authoring bug).
    conn = InMemoryConnection(fail_on={"CREATE TABLE a (id int);"})
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    report1 = runner.run(files)
    assert report1.stopped_on.path.name == "001_a.sql"
    assert conn.recorded("001_a.sql").success is False

    # Edit the failed migration and re-run — must NOT abort on drift.
    (migrations / "001_a.sql").write_text("CREATE TABLE a (id bigint);", encoding="utf-8")
    conn.fail_on.clear()
    files = MigrationRunner.gather_files([(migrations, "migrations")])
    report2 = runner.run(files)

    assert report2.ok
    assert "CREATE TABLE a (id bigint);" in conn.applied_bodies


def test_dry_run_does_not_apply(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    report = runner.run(files, dry_run=True)

    assert report.ok
    assert report.counts["dry-run"] == 3
    assert conn.applied_bodies == []  # nothing executed
    assert conn.applied_filenames() == []  # nothing recorded


def test_read_error_halts(tmp_path: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    missing = tmp_path / "missing" / "001.sql"  # parent does not exist

    report = runner.run([(missing, "migrations")])

    assert not report.ok
    assert report.stopped_on.status == "read-error"


def test_mark_applied_records_without_running_ddl(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(migrations, "migrations")])

    n = runner.mark_applied(files)

    assert n == 3
    assert conn.applied_bodies == []  # no DDL executed
    assert sorted(conn.applied_filenames()) == ["001_a.sql", "002_b.sql", "003_c.sql"]
    # A subsequent real run skips them all (checksums match).
    report = runner.run(files)
    assert report.counts[SKIPPED] == 3


def test_multiple_dirs_visited_in_order(tmp_path: Path):
    m = tmp_path / "migrations"
    p = tmp_path / "policies"
    m.mkdir()
    p.mkdir()
    _write(m, "001_a.sql", "CREATE TABLE a (id int);")
    _write(p, "001_pol.sql", "CREATE POLICY x ON a;")

    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    files = MigrationRunner.gather_files([(m, "migrations"), (p, "policies")])

    runner.run(files)

    # migrations dir fully before policies dir.
    assert conn.applied_bodies == ["CREATE TABLE a (id int);", "CREATE POLICY x ON a;"]
    assert conn.recorded("001_pol.sql").source_dir == "policies"


def test_migration_body_that_is_an_insert_is_applied(tmp_path: Path):
    # A migration body may itself be an INSERT; the fake must treat it as a body,
    # not mistake it for a tracking-table upsert.
    d = tmp_path / "migrations"
    d.mkdir()
    _write(d, "001_seed.sql", "INSERT INTO widgets (id) VALUES (1);")

    conn = InMemoryConnection()
    runner = MigrationRunner(conn)
    report = runner.run(MigrationRunner.gather_files([(d, "migrations")]))

    assert report.ok
    assert report.counts[APPLIED] == 1
    assert conn.applied_bodies == ["INSERT INTO widgets (id) VALUES (1);"]
    assert conn.applied_filenames() == ["001_seed.sql"]


def test_custom_tracking_table_name(migrations: Path):
    conn = InMemoryConnection()
    runner = MigrationRunner(conn, tracking_table="my_app_migrations")
    assert "my_app_migrations" in runner._tracking_ddl()
    assert "my_app_migrations" in runner._record_sql()
    runner.run(MigrationRunner.gather_files([(migrations, "migrations")]))
    assert conn.applied_filenames() == ["001_a.sql", "002_b.sql", "003_c.sql"]
