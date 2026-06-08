"""Optional psycopg-backed connection adapter.

Wraps a live psycopg (v3) connection so it satisfies the
:class:`~sql_migration_runner.runner.Connection` contract. ``psycopg`` is an
**optional** dependency: importing this module without it installed raises a
clear, actionable error rather than an opaque ``ModuleNotFoundError``.

    pip install "idempotent-sql-migration-runner[psycopg]"
    # or
    pip install "psycopg[binary]>=3.1"

The runner records the tracking row in the same transaction as the migration
body, so this adapter must be opened in **manual-commit** mode (``autocommit=False``,
which is psycopg's default). Multi-statement migration files (functions, DO
blocks, several CREATE statements) need session semantics, so prefer a direct
session connection over a transaction-mode pooler.
"""
from __future__ import annotations

from typing import Optional

try:  # degrade-open: psycopg is optional.
    import psycopg  # type: ignore

    _HAVE_PSYCOPG = True
except ImportError:  # pragma: no cover - exercised only when psycopg absent
    psycopg = None  # type: ignore
    _HAVE_PSYCOPG = False


class PsycopgUnavailable(RuntimeError):
    """Raised when the psycopg adapter is used but psycopg is not installed."""


def psycopg_available() -> bool:
    """True if ``psycopg`` could be imported (the adapter is usable)."""
    return _HAVE_PSYCOPG


class PsycopgConnection:
    """A :class:`~sql_migration_runner.runner.Connection` over a psycopg connection.

    Parameters
    ----------
    dsn:
        A libpq connection string (e.g. ``postgresql://user:pass@host:5432/db``).
        Mutually exclusive with ``connection``.
    connection:
        An already-open psycopg connection to wrap (the adapter will not close
        it). Mutually exclusive with ``dsn``.
    connect_timeout:
        Passed to ``psycopg.connect`` when ``dsn`` is given.
    """

    def __init__(
        self,
        dsn: Optional[str] = None,
        *,
        connection: object = None,
        connect_timeout: int = 30,
    ) -> None:
        if not _HAVE_PSYCOPG:
            raise PsycopgUnavailable(
                "psycopg is not installed. Run: "
                'pip install "idempotent-sql-migration-runner[psycopg]"'
            )
        if connection is not None and dsn is not None:
            raise ValueError("pass either dsn or connection, not both")
        if connection is None and dsn is None:
            raise ValueError("pass a dsn or an open connection")
        self._owns = connection is None
        self._conn = (
            connection
            if connection is not None
            else psycopg.connect(dsn, connect_timeout=connect_timeout, autocommit=False)  # type: ignore[union-attr]
        )
        self._cur = self._conn.cursor()

    # ── Connection contract ─────────────────────────────────────────
    def execute(self, sql: str, params: Optional[tuple] = None) -> None:
        self._cur.execute(sql, params)

    def fetchone(self) -> Optional[tuple]:
        return self._cur.fetchone()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    # ── lifecycle ────────────────────────────────────────────────────
    def close(self) -> None:
        """Close the cursor and (if we opened it) the underlying connection."""
        try:
            self._cur.close()
        finally:
            if self._owns:
                self._conn.close()

    def __enter__(self) -> "PsycopgConnection":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
