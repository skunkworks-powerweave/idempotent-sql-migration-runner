"""Smoke test: the package and every public symbol import cleanly."""


def test_package_imports():
    import sql_migration_runner  # noqa: F401

    assert sql_migration_runner.__version__


def test_public_symbols_present():
    import sql_migration_runner as smr

    for name in (
        "MigrationRunner",
        "RunReport",
        "FileResult",
        "Connection",
        "sha256_text",
        "tracking_table_template_path",
        "InMemoryConnection",
        "APPLIED",
        "SKIPPED",
        "CHANGED_ABORT",
        "FAILED",
        "READ_ERROR",
    ):
        assert hasattr(smr, name), f"missing public symbol: {name}"
        assert name in smr.__all__, f"{name} not exported in __all__"


def test_tracking_template_ships():
    from sql_migration_runner import tracking_table_template_path

    p = tracking_table_template_path()
    assert p.exists(), "bundled tracking-table DDL template missing"
    assert "CREATE TABLE IF NOT EXISTS" in p.read_text(encoding="utf-8")
