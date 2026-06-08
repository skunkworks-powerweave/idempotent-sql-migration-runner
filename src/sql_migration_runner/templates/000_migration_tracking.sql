-- 000_migration_tracking.sql
-- Forward-only (no down migration); drop the tracking table manually if ever needed.
--
-- Migration-tracking table. Named so it sorts FIRST under the lexicographic
-- apply glob, bootstrapping before any other file. The runner records every
-- applied file here (filename + sha256 + timestamp) so re-runs skip applied
-- files, abort loudly on a changed (edited) file, and resume after a partial
-- failure.
--
-- Idempotent: CREATE TABLE IF NOT EXISTS, and the runner also bootstraps an
-- identical shape at startup (MigrationRunner.ensure_tracking), so this file is
-- safe to (re-)apply at any time.
--
-- The table name below MUST match MigrationRunner(tracking_table=...). The
-- default runner table name is `schema_migrations`; this template uses the same.

CREATE TABLE IF NOT EXISTS schema_migrations (
    filename        TEXT PRIMARY KEY,
    checksum_sha256 TEXT        NOT NULL,
    applied_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    applied_by      TEXT        NOT NULL DEFAULT current_user,
    duration_ms     INTEGER,
    success         BOOLEAN     NOT NULL DEFAULT TRUE,
    error_text      TEXT,
    source_dir      TEXT        NOT NULL DEFAULT 'migrations'
);

COMMENT ON TABLE schema_migrations IS
  'Tracks which *.sql files have been applied to this database. Driven by '
  'sql_migration_runner.MigrationRunner. filename PK = O(1) skip-if-applied; '
  'checksum_sha256 detects post-apply drift (edited migration => loud abort, '
  'never silent skip/re-run); success=FALSE rows record a partial failure for '
  'resume.';
