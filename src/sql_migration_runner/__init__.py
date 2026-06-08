"""sql_migration_runner — a checksum-tracked, resume-on-failure SQL migration runner.

Public API:

    from sql_migration_runner import (
        MigrationRunner, RunReport, FileResult, Connection, sha256_text,
        APPLIED, SKIPPED, DRY_RUN, CHANGED_ABORT, FAILED, READ_ERROR,
        InMemoryConnection,
    )

The DB connection is an injectable adapter (``execute`` / ``fetchone`` /
``commit`` / ``rollback``), so the ordering + checksum + skip-if-applied +
drift-abort + resume logic is fully testable with the bundled in-memory fake.
An optional psycopg-backed adapter is in ``sql_migration_runner.psycopg_adapter``.

See ``docs/API.md`` and ``examples/minimal``.
"""
from __future__ import annotations

from .memory import InMemoryConnection, MigrationBodyError
from .runner import (
    APPLIED,
    CHANGED_ABORT,
    Connection,
    DRY_RUN,
    FAILED,
    FileResult,
    HALTING_STATUSES,
    MigrationRunner,
    READ_ERROR,
    RunReport,
    SKIPPED,
    sha256_text,
    tracking_table_template_path,
)

__all__ = [
    "MigrationRunner",
    "RunReport",
    "FileResult",
    "Connection",
    "sha256_text",
    "tracking_table_template_path",
    "APPLIED",
    "SKIPPED",
    "DRY_RUN",
    "CHANGED_ABORT",
    "FAILED",
    "READ_ERROR",
    "HALTING_STATUSES",
    "InMemoryConnection",
    "MigrationBodyError",
]

__version__ = "1.0.0"
