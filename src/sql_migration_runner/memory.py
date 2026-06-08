"""An in-memory connection adapter that makes the runner testable offline.

:class:`InMemoryConnection` satisfies the :class:`~sql_migration_runner.runner.Connection`
contract (``execute`` / ``fetchone`` / ``commit`` / ``rollback``) without a real
database. It recognises exactly the three statement shapes the runner emits:

  - ``CREATE TABLE IF NOT EXISTS <tracking_table> (...)`` — bootstrap the table,
  - ``SELECT checksum_sha256, success FROM <tracking_table> WHERE filename = %s`` — read a prior row,
  - ``INSERT INTO <tracking_table> ... ON CONFLICT (filename) DO UPDATE ...`` — upsert a tracking row.

Any other statement is treated as a *migration body*: it is appended to
``applied_bodies`` on commit, UNLESS its checksum (or the file's recorded
filename) is registered in ``fail_on`` — in which case ``execute`` raises, so a
mid-run failure can be simulated for resume tests.

Transaction semantics are honoured: tracking upserts and applied bodies are held
in a pending buffer that ``commit`` flushes and ``rollback`` discards. This lets
the same skip / drift-abort / atomic-record / resume logic run identically in a
test and against Postgres.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class _Row:
    checksum_sha256: str
    success: bool
    duration_ms: Optional[int]
    source_dir: str
    error_text: Optional[str]


class MigrationBodyError(Exception):
    """Raised by :class:`InMemoryConnection` to simulate a failing migration body."""


@dataclass
class InMemoryConnection:
    """A duck-typed, transaction-aware fake of a DB connection.

    Parameters
    ----------
    fail_on:
        A set of strings; if a migration body's SHA-256 OR raw SQL text is in
        this set, ``execute`` raises :class:`MigrationBodyError`. Used to simulate
        a mid-run failure for resume testing.
    """

    fail_on: set = field(default_factory=set)

    # Committed state.
    table_exists: bool = False
    rows: Dict[str, _Row] = field(default_factory=dict)
    applied_bodies: List[str] = field(default_factory=list)

    # Transaction buffers + last-query cursor.
    _pending_rows: Dict[str, _Row] = field(default_factory=dict)
    _pending_bodies: List[str] = field(default_factory=list)
    _pending_create: bool = False
    _last_fetch: Optional[Tuple[str, bool]] = None

    # ── Connection contract ─────────────────────────────────────────
    def execute(self, sql: str, params: Optional[tuple] = None) -> None:
        norm = sql.strip()
        upper = norm.upper()
        self._last_fetch = None

        # The runner emits exactly three internal statements; everything else is
        # a migration body. We key the internal statements on their distinctive
        # signatures (NOT a bare "INSERT INTO", since a migration body may itself
        # be an INSERT) so the fake never mistakes a body for tracking I/O.
        if upper.startswith("CREATE TABLE IF NOT EXISTS") and "CHECKSUM_SHA256" in upper:
            self._pending_create = True
            return

        if upper.startswith("SELECT CHECKSUM_SHA256, SUCCESS FROM"):
            filename = params[0] if params else None
            row = self.rows.get(filename)
            self._last_fetch = (row.checksum_sha256, row.success) if row else None
            return

        if upper.startswith("INSERT INTO") and "ON CONFLICT (FILENAME)" in upper:
            # (filename, checksum, duration_ms, source_dir, success, error_text)
            filename, checksum, duration_ms, source_dir, success, error_text = params
            self._pending_rows[filename] = _Row(
                checksum_sha256=checksum,
                success=bool(success),
                duration_ms=duration_ms,
                source_dir=source_dir,
                error_text=error_text,
            )
            return

        # Anything else is a migration body.
        if sql in self.fail_on:
            raise MigrationBodyError(f"simulated failure applying body: {sql!r}")
        # Allow matching by the body's checksum too (convenient for tests).
        import hashlib

        digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        if digest in self.fail_on:
            raise MigrationBodyError(f"simulated failure applying body sha256={digest[:12]}")
        self._pending_bodies.append(sql)

    def fetchone(self) -> Optional[Tuple[str, bool]]:
        return self._last_fetch

    def commit(self) -> None:
        if self._pending_create:
            self.table_exists = True
        self.rows.update(self._pending_rows)
        self.applied_bodies.extend(self._pending_bodies)
        self._clear_pending()

    def rollback(self) -> None:
        self._clear_pending()

    def _clear_pending(self) -> None:
        self._pending_rows = {}
        self._pending_bodies = []
        self._pending_create = False
        self._last_fetch = None

    # ── introspection helpers for tests ─────────────────────────────
    def applied_filenames(self) -> List[str]:
        """Filenames recorded with ``success=True``, in insertion order."""
        return [f for f, r in self.rows.items() if r.success]

    def recorded(self, filename: str) -> Optional[_Row]:
        return self.rows.get(filename)
