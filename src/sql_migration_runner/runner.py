"""Checksum-tracked, resume-on-failure SQL migration runner.

Applies ``*.sql`` files from one or more directories in lexicographic order
against an injectable database connection. Every applied file is recorded in a
tracking table (filename + sha256), so a plain re-run:

  - SKIPS files already applied with a matching checksum,
  - ABORTS loudly if an already-applied file's bytes changed (migrations are
    immutable — add a new forward file instead of editing one),
  - APPLIES new/pending files, recording the tracking row in the SAME
    transaction as the migration body (atomic), and
  - on failure, records a ``success=FALSE`` row (for resume) and STOPS (later
    migrations may depend on the failed one).

The DB connection is a caller-supplied adapter exposing ``execute`` / ``fetchone``
/ ``commit`` / ``rollback`` (see :class:`Connection`), so the ordering + checksum
+ skip-if-applied + drift-abort + resume logic is fully exercisable in-process
with an in-memory fake (see :mod:`sql_migration_runner.memory`). An optional
psycopg-backed adapter lives in :mod:`sql_migration_runner.psycopg_adapter`.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


# ── status vocabulary ──────────────────────────────────────────────
APPLIED = "applied"
SKIPPED = "skipped"
DRY_RUN = "dry-run"
CHANGED_ABORT = "changed-abort"
FAILED = "failed"
READ_ERROR = "read-error"

#: Statuses that halt the run immediately (later files may depend on this one).
HALTING_STATUSES = (FAILED, CHANGED_ABORT, READ_ERROR)


class Connection:
    """The injectable DB adapter contract (documentation-only base class).

    A connection is any object exposing the methods below. You do **not** have
    to subclass this — :class:`sql_migration_runner.memory.InMemoryConnection`
    and the optional psycopg adapter both satisfy it structurally (duck-typed).

    - ``execute(sql, params=None)`` — run a statement (DDL or DML).
    - ``fetchone()`` — return the first row of the last ``execute`` as a tuple, or ``None``.
    - ``commit()`` — commit the open transaction.
    - ``rollback()`` — roll back the open transaction.
    """

    def execute(self, sql: str, params: Optional[tuple] = None) -> None:  # pragma: no cover - contract
        raise NotImplementedError

    def fetchone(self) -> Optional[tuple]:  # pragma: no cover - contract
        raise NotImplementedError

    def commit(self) -> None:  # pragma: no cover - contract
        raise NotImplementedError

    def rollback(self) -> None:  # pragma: no cover - contract
        raise NotImplementedError


@dataclass(frozen=True)
class FileResult:
    """The outcome of applying (or skipping) one migration file."""

    path: Path
    source_dir: str
    status: str
    message: str
    checksum: str = ""


@dataclass
class RunReport:
    """Aggregate outcome of a full :meth:`MigrationRunner.run`."""

    results: List[FileResult] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=dict)
    stopped_on: Optional[FileResult] = None

    @property
    def ok(self) -> bool:
        """True if the run completed without halting on a failure/drift/read error."""
        return self.stopped_on is None


def sha256_text(text: str) -> str:
    """SHA-256 hex digest of ``text`` (UTF-8). The migration-immutability anchor."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tracking_table_template_path() -> Path:
    """Path to the bundled ``000_migration_tracking.sql`` DDL template.

    Drop this file first in your migrations directory (it sorts first under the
    lexicographic glob), or simply rely on :meth:`MigrationRunner.ensure_tracking`,
    which bootstraps an identical shape at startup.
    """
    return Path(__file__).resolve().parent / "templates" / "000_migration_tracking.sql"


class MigrationRunner:
    """Apply checksum-tracked SQL migrations through an injectable connection.

    Parameters
    ----------
    connection:
        A :class:`Connection`-shaped adapter (``execute`` / ``fetchone`` /
        ``commit`` / ``rollback``). Injected so the runner is testable offline.
    tracking_table:
        Name of the table that records applied files. Created by
        :meth:`ensure_tracking` if absent. Defaults to ``schema_migrations``.
    idempotent_dirs:
        Source-dir labels whose files use ``CREATE OR REPLACE`` / ``IF NOT
        EXISTS`` and are safe to re-apply, so a changed checksum there is a
        legitimate re-apply rather than a drift abort. Files from any dir NOT in
        this set are treated as immutable (changed checksum => halt). Defaults to
        ``()`` (every dir is immutable).
    """

    def __init__(
        self,
        connection: Connection,
        *,
        tracking_table: str = "schema_migrations",
        idempotent_dirs: Iterable[str] = (),
    ) -> None:
        self.conn = connection
        self.tracking_table = tracking_table
        self.idempotent_dirs = frozenset(idempotent_dirs)

    # ── SQL builders (table name is hoisted to a parameter) ─────────
    def _tracking_ddl(self) -> str:
        return (
            "CREATE TABLE IF NOT EXISTS {t} (\n"
            "    filename        TEXT PRIMARY KEY,\n"
            "    checksum_sha256 TEXT        NOT NULL,\n"
            "    applied_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),\n"
            "    applied_by      TEXT        NOT NULL DEFAULT current_user,\n"
            "    duration_ms     INTEGER,\n"
            "    success         BOOLEAN     NOT NULL DEFAULT TRUE,\n"
            "    error_text      TEXT,\n"
            "    source_dir      TEXT        NOT NULL DEFAULT 'migrations'\n"
            ");"
        ).format(t=self.tracking_table)

    def _record_sql(self) -> str:
        return (
            "INSERT INTO {t}\n"
            "    (filename, checksum_sha256, duration_ms, source_dir, success, error_text)\n"
            "VALUES (%s, %s, %s, %s, %s, %s)\n"
            "ON CONFLICT (filename) DO UPDATE SET\n"
            "    checksum_sha256 = EXCLUDED.checksum_sha256,\n"
            "    applied_at = NOW(),\n"
            "    duration_ms = EXCLUDED.duration_ms,\n"
            "    source_dir = EXCLUDED.source_dir,\n"
            "    success = EXCLUDED.success,\n"
            "    error_text = EXCLUDED.error_text;"
        ).format(t=self.tracking_table)

    def _prior_sql(self) -> str:
        return "SELECT checksum_sha256, success FROM {t} WHERE filename = %s".format(
            t=self.tracking_table
        )

    # ── tracking-table lifecycle ────────────────────────────────────
    def ensure_tracking(self) -> None:
        """Create the tracking table if it does not exist (idempotent)."""
        self.conn.execute(self._tracking_ddl())
        self.conn.commit()

    def _prior(self, filename: str) -> Optional[Tuple[str, bool]]:
        """Return (checksum, success) for a previously-recorded file, else None."""
        try:
            self.conn.execute(self._prior_sql(), (filename,))
            row = self.conn.fetchone()
        finally:
            self.conn.rollback()  # end the read-only tx so the next apply starts clean
        return (row[0], row[1]) if row else None

    def _record(
        self,
        filename: str,
        checksum: str,
        duration_ms: int,
        source_dir: str,
        success: bool,
        error_text: Optional[str],
    ) -> None:
        self.conn.execute(
            self._record_sql(),
            (filename, checksum, duration_ms, source_dir, success, error_text),
        )
        self.conn.commit()

    # ── file discovery ──────────────────────────────────────────────
    @staticmethod
    def gather_files(dirs: Iterable[Tuple[Path, str]]) -> List[Tuple[Path, str]]:
        """Return ``(path, source_dir)`` pairs for every ``*.sql`` in apply order.

        ``dirs`` is an iterable of ``(directory, source_dir_label)``. Within each
        directory, files are sorted lexicographically; directories are visited in
        the order given. Missing directories are skipped.
        """
        out: List[Tuple[Path, str]] = []
        for d, label in dirs:
            d = Path(d)
            if not d.exists():
                continue
            out.extend((p, label) for p in sorted(d.glob("*.sql")))
        return out

    # ── apply one file ──────────────────────────────────────────────
    def apply_one(self, path: Path, source_dir: str, *, dry_run: bool = False) -> FileResult:
        """Apply one SQL file. Returns a :class:`FileResult`.

        Status is one of ``applied`` / ``skipped`` / ``dry-run`` /
        ``changed-abort`` / ``failed`` / ``read-error``.
        """
        path = Path(path)
        try:
            sql = path.read_text(encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            return FileResult(path, source_dir, READ_ERROR, f"read failed: {e}")

        checksum = sha256_text(sql)
        prior = self._prior(path.name)
        if prior and prior[1] and prior[0] == checksum:
            return FileResult(path, source_dir, SKIPPED, "SKIP (already applied, checksum matches)", checksum)
        if prior and prior[1] and prior[0] != checksum:
            # Only a SUCCESSFULLY-applied migration is immutable. A changed
            # checksum there means someone edited an applied migration; abort. (A
            # previously FAILED migration, prior[1] is False, may be edited +
            # re-applied — that's how we fix an authoring bug.) Dirs flagged as
            # idempotent use CREATE OR REPLACE / IF NOT EXISTS and are re-appliable
            # by design, so a changed checksum there is a legitimate re-apply.
            if source_dir not in self.idempotent_dirs:
                return FileResult(
                    path,
                    source_dir,
                    CHANGED_ABORT,
                    (
                        "CHECKSUM MISMATCH — this migration was applied then edited. "
                        "Migrations are immutable; add a new forward migration "
                        "instead of changing this one."
                    ),
                    checksum,
                )
            # fall through to re-apply for idempotent dirs

        if dry_run:
            return FileResult(path, source_dir, DRY_RUN, f"DRY-RUN ({len(sql):,} bytes) would apply", checksum)

        started = time.time()
        try:
            self.conn.execute(sql)
            # record tracking row in the SAME transaction as the body
            self._record_in_txn(path.name, checksum, int((time.time() - started) * 1000), source_dir, True, None)
            self.conn.commit()
            return FileResult(path, source_dir, APPLIED, f"OK ({time.time() - started:.1f}s)", checksum)
        except Exception as e:  # noqa: BLE001
            self.conn.rollback()
            try:
                self._record(
                    path.name,
                    checksum,
                    int((time.time() - started) * 1000),
                    source_dir,
                    False,
                    f"{type(e).__name__}: {str(e)[:400]}",
                )
            except Exception:
                self.conn.rollback()
            return FileResult(path, source_dir, FAILED, f"FAIL: {type(e).__name__}: {str(e)[:200]}", checksum)

    def _record_in_txn(
        self,
        filename: str,
        checksum: str,
        duration_ms: int,
        source_dir: str,
        success: bool,
        error_text: Optional[str],
    ) -> None:
        """Record the tracking row WITHOUT committing — atomic with the body."""
        self.conn.execute(
            self._record_sql(),
            (filename, checksum, duration_ms, source_dir, success, error_text),
        )

    # ── the loop ─────────────────────────────────────────────────────
    def run(self, files: Iterable[Tuple[Path, str]], *, dry_run: bool = False) -> RunReport:
        """Apply ``files`` (``(path, source_dir)`` pairs) in the order given.

        Ensures the tracking table exists, then applies each file. Halts on the
        first ``failed`` / ``changed-abort`` / ``read-error`` (recording it in
        ``report.stopped_on``) so a later re-run resumes from the offending file.
        """
        self.ensure_tracking()
        report = RunReport(counts={APPLIED: 0, SKIPPED: 0, DRY_RUN: 0, FAILED: 0, CHANGED_ABORT: 0, READ_ERROR: 0})
        for path, source_dir in files:
            result = self.apply_one(Path(path), source_dir, dry_run=dry_run)
            report.results.append(result)
            report.counts[result.status] = report.counts.get(result.status, 0) + 1
            if result.status in HALTING_STATUSES:
                report.stopped_on = result
                return report
        return report

    def mark_applied(self, files: Iterable[Tuple[Path, str]]) -> int:
        """Record ``files`` as applied WITHOUT running their DDL (live back-fill).

        Useful when a database already has the schema and you are adopting
        tracking after the fact. Returns the count of files recorded.
        """
        self.ensure_tracking()
        n = 0
        for path, source_dir in files:
            path = Path(path)
            self._record(
                path.name,
                sha256_text(path.read_text(encoding="utf-8")),
                0,
                source_dir,
                True,
                "marked-applied (back-fill, no DDL)",
            )
            n += 1
        return n
