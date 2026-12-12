"""Disposable additive upgrade and backup/restore acceptance."""

import os
from pathlib import Path

import pytest
from conftest import API, ROOT
from factoryflow.bootstrap import create_app
from factoryflow.platform.backup import restore_backup
from factoryflow.platform.config import Settings
from factoryflow.platform.migrations import upgrade_database
from sqlalchemy import text
from sqlalchemy.engine import make_url
from test_archive_migration import owned_database
from test_postgres_statement_lifecycle import command
from test_receivables import entry, finance, formal


def test_0021_existing_formal_settlement_backfills_without_changing_evidence(pg):
    statement, _, _ = formal(pg)
    with pg.owner.begin() as conn:
        before = (
            conn.execute(
                text(
                    "SELECT snapshot FROM statement_events WHERE statement_id=:id ORDER BY version"
                ),
                {"id": statement["id"]},
            )
            .scalars()
            .all()
        )
        # This fixture is a randomly named disposable database. Remove P2 only to recreate
        # the exact prior 0021 schema with already-confirmed synthetic business evidence.
        assert pg.database.startswith("ff_test_")
        conn.execute(text("DROP TRIGGER financed_settlement_guard ON statements"))
        conn.execute(text("DROP TRIGGER settlement_receivable ON statement_events"))
        conn.execute(text("DROP TABLE receivable_entries,receivables CASCADE"))
        for function in (
            "guard_receivable_entry",
            "guard_receivable",
            "sync_settlement_receivable",
            "guard_financed_settlement",
            "check_receivable_totals",
        ):
            conn.execute(text(f"DROP FUNCTION {function}()"))
        conn.execute(text("UPDATE alembic_version SET version_num='0021_delivery_exceptions'"))
    upgrade_database(pg.owner, ROOT)
    result = finance(pg, statement)
    assert result["amount"] == "1000.00" and result["entries"] == []
    with pg.owner.connect() as conn:
        after = (
            conn.execute(
                text(
                    "SELECT snapshot FROM statement_events WHERE statement_id=:id ORDER BY version"
                ),
                {"id": statement["id"]},
            )
            .scalars()
            .all()
        )
        assert after == before


def test_finance_backup_restore_keeps_ledger_terms_balances_and_immutable_evidence(pg, tmp_path):
    binary = Path(
        os.environ.get("FACTORYFLOW_PG_BIN", str(ROOT / ".tools/postgresql-18.6-4/pgsql/bin"))
    )
    if not (binary / ("pg_dump.exe" if os.name == "nt" else "pg_dump")).is_file():
        pytest.skip("Explicit prepared PostgreSQL backup binary required")
    statement, _, _ = formal(pg)
    command(
        pg,
        f"/api/v1/receivables/{statement['id']}/terms",
        {"customer_id": pg.customer_id, "due_on": "2027-01-15", "terms": "Synthetic net 30"},
    )
    assert entry(pg, statement, amount="600.01").status_code == 200
    assert entry(pg, statement, "refund", "20.01").status_code == 200
    assert entry(pg, statement, "invoice", "1000").status_code == 200
    expected = finance(pg, statement)
    assert expected["net_received"] == "580.00" and expected["remaining"] == "399.99"
    raw = pg.runtime.receivables.detail(pg.actor, statement["id"])
    backup = tmp_path / "finance-backup"
    pg.runtime.backup(backup, binary)
    with owned_database(pg, "ff_finance_restore_") as (database, admin):
        objects = tmp_path / "restored-objects"
        restore_backup(admin, database, objects, backup, binary, ROOT)
        # Compare the stored ledger and its HTTP projection separately under the runtime role.
        url = make_url(pg.settings.database_url).set(database=database)
        settings = Settings(url.render_as_string(hide_password=False), objects)
        restored = create_app(settings=settings)
        try:
            assert restored.state.services.receivables.detail(pg.actor, statement["id"]) == raw
            client = API(restored)
            client.login()
            response = client.request("GET", f"/api/v1/receivables/{statement['id']}")
            assert response.status_code == 200
            assert response.json() == expected
        finally:
            restored.state.services.close()
