"""Tests for the optional psycopg adapter.

The adapter is a thin pass-through; psycopg itself is optional. These tests
exercise the degrade-open behaviour and the contract surface without needing a
live database.
"""

import pytest

from sql_migration_runner import psycopg_adapter as pa


def test_psycopg_available_is_bool():
    assert isinstance(pa.psycopg_available(), bool)


def test_constructor_rejects_no_args_when_present():
    if not pa.psycopg_available():
        pytest.skip("psycopg not installed")
    with pytest.raises(ValueError):
        pa.PsycopgConnection()


def test_constructor_rejects_both_args_when_present():
    if not pa.psycopg_available():
        pytest.skip("psycopg not installed")
    with pytest.raises(ValueError):
        pa.PsycopgConnection(dsn="postgresql://x", connection=object())


def test_missing_psycopg_raises_clear_error(monkeypatch):
    # Force the "not installed" branch regardless of the host environment.
    monkeypatch.setattr(pa, "_HAVE_PSYCOPG", False)
    with pytest.raises(pa.PsycopgUnavailable) as exc:
        pa.PsycopgConnection(dsn="postgresql://x")
    assert "psycopg" in str(exc.value)


def test_adapter_satisfies_connection_contract_with_a_fake():
    # A minimal fake psycopg connection proves the adapter wires execute/fetch/
    # commit/rollback through to the underlying cursor/connection correctly.
    if not pa.psycopg_available():
        # Even without psycopg installed, we can construct via an injected
        # connection only when the import succeeded; so skip otherwise.
        pytest.skip("psycopg not installed")

    calls = []

    class _Cur:
        def execute(self, sql, params=None):
            calls.append(("execute", sql, params))

        def fetchone(self):
            calls.append(("fetchone",))
            return ("abc", True)

        def close(self):
            calls.append(("cur.close",))

    class _Conn:
        def cursor(self):
            return _Cur()

        def commit(self):
            calls.append(("commit",))

        def rollback(self):
            calls.append(("rollback",))

        def close(self):
            calls.append(("conn.close",))

    adapter = pa.PsycopgConnection(connection=_Conn())
    adapter.execute("SELECT 1", (1,))
    assert adapter.fetchone() == ("abc", True)
    adapter.commit()
    adapter.rollback()
    adapter.close()  # does NOT close an injected connection
    kinds = [c[0] for c in calls]
    assert kinds == ["execute", "fetchone", "commit", "rollback", "cur.close"]
