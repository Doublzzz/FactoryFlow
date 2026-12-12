"""Synthetic HTTP + real PostgreSQL finance acceptance."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.receivables.domain.amounts import money
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_postgres_statement_lifecycle import approve, command, reserve, settle, setup_statement


def formal(pg, currency="CNY"):
    statement, source, sent, feedback = setup_statement(pg, currency=currency)
    approval = approve(pg, statement, source, sent, feedback, "100")
    allocation = reserve(pg, statement, approval, "100")
    result = settle(pg, statement)
    return result, allocation, feedback


def entry(pg, statement, action="receipt", amount="600.00", key=None, **extra):
    return pg.api.command(
        f"/api/v1/receivables/{statement['id']}/entries/{action}",
        {
            "customer_id": pg.customer_id,
            "amount": amount,
            "occurred_on": "2026-12-11",
            "reference": "SYN-REF-001",
            "reason": "Synthetic checked evidence",
            **extra,
        },
        key,
    )


def finance(pg, statement):
    r = pg.api.request("GET", f"/api/v1/receivables/{statement['id']}")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("currency", ["CNY", "USD"])
def test_full_finance_cycle_snapshots_replay_reversals(pg, currency):
    statement, _, _ = formal(pg, currency)
    initial = finance(pg, statement)
    assert Decimal(initial["amount"]) == 1000
    assert initial["terms"] is None and initial["due_on"] is None
    terms = {
        "customer_id": pg.customer_id,
        "due_on": "2027-01-15",
        "terms": "Synthetic net 30 days",
    }
    key = str(uuid4())
    path = f"/api/v1/receivables/{statement['id']}/terms"
    assert pg.api.command(path, terms, key).status_code == 200
    assert pg.api.command(path, terms, key).status_code == 200
    assert pg.api.command(path, terms).status_code == 409
    key = str(uuid4())
    first = entry(pg, statement, key=key)
    assert first.status_code == 200, first.text
    assert Decimal(first.json()["remaining"]) == 400
    assert entry(pg, statement, key=key).json() == first.json()
    assert entry(pg, statement, amount="599", key=key).status_code == 409
    assert entry(pg, statement, amount="400").status_code == 200
    assert entry(pg, statement, amount="0.01").status_code == 409
    refunded = entry(pg, statement, "refund", "100")
    assert refunded.status_code == 200, refunded.text
    assert Decimal(refunded.json()["remaining"]) == 0
    assert Decimal(refunded.json()["refunded"]) == 100
    assert Decimal(refunded.json()["net_received"]) == 900
    assert entry(pg, statement, "refund", "901").status_code == 409
    first_id = first.json()["entries"][0]["id"]
    assert entry(pg, statement, "void", "600", reverses_id=first_id).status_code == 200
    assert entry(pg, statement, "void", "600", reverses_id=first_id).status_code == 409
    assert entry(pg, statement, amount="600").status_code == 200
    invoice = entry(pg, statement, "invoice", "1000")
    assert invoice.status_code == 200, invoice.text
    invoice_id = invoice.json()["entries"][-1]["id"]
    cancelled = entry(pg, statement, "invoice_cancel", "1000", reverses_id=invoice_id)
    assert cancelled.status_code == 200, cancelled.text
    assert Decimal(cancelled.json()["invoiced"]) == 0
    assert entry(pg, statement, "invoice_cancel", "1000", reverses_id=invoice_id).status_code == 409
    page = pg.api.request(
        "GET", f"/api/v1/receivables?customer_id={pg.customer_id}&currency={currency}"
    )
    assert page.status_code == 200, page.text
    assert Decimal(page.json()["totals"]["remaining"]) == 0
    assert Decimal(page.json()["totals"]["net_received"]) == 900
    assert len(page.json()["items"]) == 1
    other_currency = "USD" if currency == "CNY" else "CNY"
    assert (
        pg.api.request(
            "GET", f"/api/v1/receivables?customer_id={pg.customer_id}&currency={other_currency}"
        ).json()["items"]
        == []
    )


@pytest.mark.parametrize("value", ["0", "-1", "1.001", "1e2", "NaN", "Infinity", 1.2, "01"])
def test_exact_money_rejects_ambiguous_or_imprecise(value):
    with pytest.raises(BusinessError):
        money(value)


def test_ownership_permission_rollback_and_refund_dependency(pg):
    statement, _, _ = formal(pg)
    customer = command(pg, "/api/v1/customers", {"full_name": "Synthetic other customer"})
    assert entry(pg, statement, customer_id=customer["id"]).status_code == 404
    assert entry(pg, statement, amount="1.001").status_code == 422
    assert len(finance(pg, statement)["entries"]) == 0
    first = entry(pg, statement, amount="100").json()
    assert entry(pg, statement, "refund", "100").status_code == 200
    assert (
        entry(pg, statement, "void", "100", reverses_id=first["entries"][0]["id"]).status_code
        == 409
    )
    viewer = replace(pg.actor, role="viewer")
    with pytest.raises(BusinessError, match="WRITE_FORBIDDEN"):
        pg.runtime.receivables.command(viewer, uuid4(), statement["id"], "terms", {})
    stranger = replace(pg.actor, organization_id=uuid4())
    with pytest.raises(BusinessError, match="RECEIVABLE_NOT_FOUND"):
        pg.runtime.receivables.detail(stranger, statement["id"])
    with pg.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM audit_events WHERE command_type LIKE 'receivable.%'")
            ).scalar_one()
            == 2
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM command_results WHERE command_type LIKE 'receivable.%'")
            ).scalar_one()
            == 2
        )


@pytest.mark.parametrize("action", ["receipt", "invoice", "refund"])
def test_financial_downstream_blocks_old_preview_and_database_change(pg, action):
    statement, allocation, feedback = formal(pg)
    body = {
        "expected_version": statement["version"],
        "allocation_id": allocation["id"],
        "quantity": "90",
        "unit_price": "10",
        "disposition": "review",
        "evidence_id": feedback["id"],
        "cause": "entry_error",
        "no_downstream_effects": True,
        "reason": "Synthetic evidence correction",
    }
    path = f"/api/v1/statements/{statement['id']}"
    preview = command(pg, path + "/correction-preview", body)
    assert preview["blockers"] == []
    if action == "refund":
        assert entry(pg, statement, amount="100").status_code == 200
    result = entry(pg, statement, action, "100")
    assert result.status_code == 200, result.text
    refreshed = command(pg, path + "/correction-preview", body)
    assert "STATEMENT_DOWNSTREAM_EFFECTS" in refreshed["blockers"]
    assert (
        pg.api.command(path + "/correct", body | {"preview_token": preview["token"]}).status_code
        == 409
    )
    with pytest.raises(IntegrityError), pg.owner.begin() as conn:
        conn.execute(
            text("UPDATE statements SET version=version+1 WHERE id=:id"), {"id": statement["id"]}
        )


def test_concurrent_last_balance_and_database_overpayment_guard(pg):
    statement, _, _ = formal(pg)
    assert entry(pg, statement, amount="999").status_code == 200
    barrier = Barrier(2)

    def pay(_):
        barrier.wait()
        try:
            pg.runtime.receivables.command(
                pg.actor,
                uuid4(),
                statement["id"],
                "receipt",
                {
                    "customer_id": pg.customer_id,
                    "amount": "1",
                    "occurred_on": "2026-12-11",
                    "reference": "SYN-CONCURRENT",
                    "reason": "Synthetic",
                    "reverses_id": None,
                },
            )
            return "ok"
        except BusinessError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(pay, range(2))) == ["RECEIVABLE_OVERPAYMENT", "ok"]
    with pytest.raises(IntegrityError), pg.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO receivable_entries(organization_id,id,statement_id,"
                "customer_id,"
                "kind,amount,occurred_on,reference,reason,actor_id) "
                "VALUES(:org,:id,:s,:c,'receipt',0.01,'2026-12-11','SYN','Synthetic',:actor)"
            ),
            {
                "org": pg.actor.organization_id,
                "id": uuid4(),
                "s": statement["id"],
                "c": pg.customer_id,
                "actor": pg.actor.user_id,
            },
        )
    assert Decimal(finance(pg, statement)["remaining"]) == 0
    with pytest.raises(IntegrityError), pg.owner.begin() as conn:
        conn.execute(
            text("UPDATE receivables SET received=0 WHERE statement_id=:id"),
            {"id": statement["id"]},
        )


def test_audit_failure_rolls_back_ledger_balance_and_idempotency(pg, monkeypatch):
    from factoryflow.platform.database import Journal

    statement, _, _ = formal(pg)

    def fail(*args):
        raise RuntimeError("Synthetic audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(Journal, "audit", fail)
        with pytest.raises(RuntimeError, match="Synthetic audit failure"):
            pg.runtime.receivables.command(
                pg.actor,
                uuid4(),
                statement["id"],
                "receipt",
                {
                    "customer_id": pg.customer_id,
                    "amount": "123.45",
                    "occurred_on": "2026-12-11",
                    "reference": "SYN-ROLLBACK",
                    "reason": "Synthetic",
                    "reverses_id": None,
                },
            )
    current = finance(pg, statement)
    assert current["entries"] == [] and Decimal(current["received"]) == 0
    with pg.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM command_results WHERE command_type='receivable.receipt'")
            ).scalar_one()
            == 0
        )


def test_correction_without_downstream_updates_receivable_and_keeps_terms(pg):
    statement, allocation, feedback = formal(pg)
    command(
        pg,
        f"/api/v1/receivables/{statement['id']}/terms",
        {"customer_id": pg.customer_id, "due_on": "2020-01-01", "terms": "Synthetic fixed terms"},
    )
    body = {
        "expected_version": statement["version"],
        "allocation_id": allocation["id"],
        "quantity": "90",
        "unit_price": "10",
        "disposition": "review",
        "evidence_id": feedback["id"],
        "cause": "entry_error",
        "no_downstream_effects": True,
        "reason": "Synthetic confirmed correction",
    }
    path = f"/api/v1/statements/{statement['id']}"
    preview = command(pg, path + "/correction-preview", body)
    corrected = command(pg, path + "/correct", body | {"preview_token": preview["token"]})
    current = finance(pg, statement)
    assert Decimal(current["amount"]) == 900
    assert current["settlement_version"] == corrected["version"]
    assert current["due_on"] == "2020-01-01" and current["overdue"] is True
    with pytest.raises(IntegrityError), pg.owner.begin() as conn:
        conn.execute(
            text("UPDATE receivables SET terms='Changed' WHERE statement_id=:id"),
            {"id": statement["id"]},
        )
    with pytest.raises(IntegrityError), pg.owner.begin() as conn:
        conn.execute(
            text("UPDATE receivables SET amount=9000 WHERE statement_id=:id"),
            {"id": statement["id"]},
        )


def test_finance_vs_formal_correction_serializes_same_statement(pg):
    statement, allocation, feedback = formal(pg)
    body = {
        "expected_version": statement["version"],
        "allocation_id": allocation["id"],
        "quantity": "90",
        "unit_price": "10",
        "disposition": "review",
        "evidence_id": feedback["id"],
        "cause": "entry_error",
        "no_downstream_effects": True,
        "reason": "Synthetic concurrent correction",
    }
    preview = command(pg, f"/api/v1/statements/{statement['id']}/correction-preview", body)
    body["preview_token"] = preview["token"]
    barrier = Barrier(2)

    def attempt(action):
        barrier.wait()
        try:
            if action == "receipt":
                pg.runtime.receivables.command(
                    pg.actor,
                    uuid4(),
                    statement["id"],
                    "receipt",
                    {
                        "customer_id": pg.customer_id,
                        "amount": "1000",
                        "occurred_on": "2026-12-11",
                        "reference": "SYN-RACE",
                        "reason": "Synthetic",
                        "reverses_id": None,
                    },
                )
            else:
                pg.runtime.statement_lifecycle.command(
                    pg.actor, uuid4(), statement["id"], "correct_settlement", body
                )
            return action + "_ok"
        except BusinessError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = sorted(pool.map(attempt, ["receipt", "correct"]))
    assert result in [
        ["STATEMENT_DOWNSTREAM_EFFECTS", "receipt_ok"],
        ["RECEIVABLE_OVERPAYMENT", "correct_ok"],
    ]
    current = finance(pg, statement)
    assert Decimal(current["received"]) <= Decimal(current["amount"])


def test_concurrent_same_key_records_once_and_void_history_still_blocks_correction(pg):
    statement, allocation, feedback = formal(pg)
    barrier = Barrier(2)
    key = uuid4()
    body = {
        "customer_id": pg.customer_id,
        "amount": "100",
        "occurred_on": "2026-12-11",
        "reference": "SYN-IDEMPOTENT",
        "reason": "Synthetic",
        "reverses_id": None,
    }

    def attempt(_):
        barrier.wait()
        return pg.runtime.receivables.command(pg.actor, key, statement["id"], "receipt", body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert results[0] == results[1]
    assert len(results[0]["entries"]) == 1
    receipt = results[0]["entries"][0]
    assert entry(pg, statement, "void", "100", reverses_id=receipt["id"]).status_code == 200
    correction = {
        "expected_version": statement["version"],
        "allocation_id": allocation["id"],
        "quantity": "90",
        "unit_price": "10",
        "disposition": "review",
        "evidence_id": feedback["id"],
        "cause": "entry_error",
        "no_downstream_effects": True,
        "reason": "Synthetic voided receipt still has history",
    }
    preview = command(pg, f"/api/v1/statements/{statement['id']}/correction-preview", correction)
    assert "STATEMENT_DOWNSTREAM_EFFECTS" in preview["blockers"]


def test_database_serializes_two_direct_receipts_on_last_balance(pg):
    statement, _, _ = formal(pg)
    barrier = Barrier(2)

    def insert(_):
        barrier.wait()
        try:
            with pg.owner.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO receivable_entries(organization_id,id,statement_id,"
                        "customer_id,"
                        "kind,amount,occurred_on,reference,reason,actor_id) "
                        "VALUES(:org,:id,:s,:c,'receipt',1000,'2026-12-11','SYN-DB-RACE',"
                        "'Synthetic direct concurrency',:actor)"
                    ),
                    {
                        "org": pg.actor.organization_id,
                        "id": uuid4(),
                        "s": statement["id"],
                        "c": pg.customer_id,
                        "actor": pg.actor.user_id,
                    },
                )
            return "ok"
        except IntegrityError:
            return "overpayment_rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(insert, range(2))) == ["ok", "overpayment_rejected"]
    current = finance(pg, statement)
    assert len(current["entries"]) == 1 and Decimal(current["received"]) == 1000


def test_open_balances_only_actual_debt_across_currencies(pg):
    path = "/api/v1/receivables/open"
    assert pg.api.request("GET", path).json() == {"items": [], "next_cursor": None}
    cny, _, _ = formal(pg)
    usd, _, _ = formal(pg, "USD")
    assert entry(pg, cny, amount="250.75").status_code == 200
    command(
        pg,
        f"/api/v1/receivables/{cny['id']}/terms",
        {"customer_id": pg.customer_id, "due_on": "2026-12-01", "terms": "Synthetic agreement"},
    )
    listing = pg.api.request("GET", path, params={"limit": 1}).json()
    (first,) = listing["items"]
    assert first["statement_id"] == listing["next_cursor"] == cny["id"]
    assert set(first) == {
        "statement_id",
        "customer_id",
        "customer_name",
        "period_start",
        "period_end",
        "due_on",
        "currency",
        "remaining",
    }
    assert first["currency"] == "CNY" and Decimal(first["remaining"]) == Decimal("749.25")
    assert first["due_on"] == "2026-12-01"
    page = pg.api.request("GET", path, params={"limit": 1, "cursor": listing["next_cursor"]}).json()
    (second,) = page["items"]
    assert page["next_cursor"] is None and second["statement_id"] == usd["id"]
    assert second["currency"] == "USD" and second["due_on"] is None
    assert entry(pg, usd, amount="1000").status_code == 200
    assert entry(pg, usd, "refund", amount="25").status_code == 200
    assert pg.api.request("GET", path).json()["items"] == [first]
    assert (
        pg.runtime.receivables.open_balances(replace(pg.actor, organization_id=uuid4()))["items"]
        == []
    )
    assert pg.runtime.receivables.open_balances(replace(pg.actor, role="viewer"))["items"] == [
        first
    ]
    assert pg.api.request("GET", path, params={"limit": 101}).status_code == 422
