"""Statement context ownership, pagination and cross-period balances on disposable PG."""

from dataclasses import replace
from uuid import uuid4

import pytest
from conftest import API
from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text
from test_postgres_mcp_queries import viewer
from test_postgres_statement_lifecycle import blank, command, detail, reserve, setup_statement


def context(client, statement, feedback):
    response = client.request(
        "GET",
        f"/api/v1/statements/{statement['id']}/check-context",
        params={"feedback_id": feedback["id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def statement_rows(pg):
    with pg.owner.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                "AND (tablename='statements' OR tablename LIKE 'statement_%') ORDER BY tablename"
            )
        ).scalars()
        return {
            table: sorted(
                connection.execute(text(f'SELECT to_jsonb(t)::text FROM "{table}" t')).scalars()
            )
            for table in tables
        }


def test_viewer_context_pages_feedback_and_never_changes_statement_facts(pg):
    statement, source, sent, feedback = setup_statement(pg, quantity="10")
    second = command(
        pg,
        f"/api/v1/statements/{statement['id']}/feedback",
        {
            "person": "Synthetic second contact",
            "occurred_on": "2026-10-04",
            "note": "Synthetic second feedback",
        },
    )
    client = viewer(pg)
    before = statement_rows(pg)
    path = f"/api/v1/statements/{statement['id']}/check-context"
    first = client.request("GET", path, params={"limit": 1})
    assert first.status_code == 200, first.text
    page = first.json()
    assert page["items"][0]["id"] == second["id"] and not page["complete"]
    last = client.request("GET", path, params={"limit": 1, "cursor": page["next_cursor"]}).json()
    assert [row["id"] for row in last["items"]] == [feedback["id"]] and last["complete"]
    actual = context(client, statement, feedback)
    assert actual["lines"][0]["source"]["quantity"] == "10"
    assert actual["lines"][0]["draft_quantity"] == "10"
    assert actual["context_digest"] == context(client, statement, feedback)["context_digest"]
    assert statement_rows(pg) == before
    assert API(pg.app).request("GET", path).status_code == 401
    refused = client.request(
        "POST",
        f"/api/v1/statements/{statement['id']}/ai-check",
        json={
            "feedback_id": feedback["id"],
            "context_digest": actual["context_digest"],
        },
    )
    assert refused.status_code == 403


def test_context_rejects_foreign_statement_feedback_and_organization(pg):
    statement, _, _, feedback = setup_statement(pg, quantity="10")
    other = blank(pg, "2026-11-01", "2026-11-30")
    response = pg.api.request(
        "GET",
        f"/api/v1/statements/{other['id']}/check-context",
        params={"feedback_id": feedback["id"]},
    )
    assert response.status_code == 409 and response.json()["code"] == "STATEMENT_EVIDENCE_MISMATCH"
    foreign = replace(pg.actor, organization_id=uuid4())
    with pytest.raises(BusinessError, match="STATEMENT_NOT_FOUND"):
        pg.runtime.statement_checks.context(foreign, statement["id"], feedback["id"])


def test_cross_period_allocation_changes_digest_and_not_original_statement_version(pg):
    statement, source, sent, feedback = setup_statement(pg, quantity="10")
    approved = command(
        pg,
        f"/api/v1/statements/{statement['id']}/approve",
        {
            "expected_version": statement["version"],
            **source,
            "sent_id": sent["id"],
            "feedback_id": feedback["id"],
            "quantity": "6",
            "unit_price": "10",
            "target_start": "2026-11-01",
            "target_end": "2026-11-30",
            "reason": "Synthetic next-period recognition",
        },
    )
    before = context(pg.api, statement, feedback)
    assert before["lines"][0]["approvals"][0]["available_quantity"] == "6"
    following = blank(pg, "2026-11-01", "2026-11-30")
    # The existing reserve command checks ownership and all available balances.
    reserve(pg, following, approved, "2")
    after = context(pg.api, statement, feedback)
    assert before["statement"]["version"] == after["statement"]["version"]
    assert after["lines"][0]["approvals"][0]["available_quantity"] == "4"
    assert after["lines"][0]["allocations"][0]["statement_id"] == following["id"]
    assert before["context_digest"] != after["context_digest"]
    assert not after["lines"][0]["can_review"]


def test_cross_period_review_transfer_uses_remaining_quantity(pg):
    statement, source, _, feedback = setup_statement(pg, quantity="10")
    reviewed = command(
        pg,
        f"/api/v1/statements/{statement['id']}/review",
        {
            "expected_version": statement["version"],
            **source,
            "quantity": "2",
            "reason": "Synthetic disputed quantity",
        },
    )
    before = context(pg.api, statement, feedback)
    following = blank(pg, "2026-11-01", "2026-11-30")
    command(
        pg,
        f"/api/v1/statements/{following['id']}/claim-review",
        {
            "expected_version": following["version"],
            "review_id": reviewed["id"],
            "review_version": reviewed["version"],
            "quantity": "1",
            "unit_price": "10",
            "reason": "Synthetic next-period review",
        },
    )
    after = context(pg.api, statement, feedback)
    assert after["statement"]["version"] == before["statement"]["version"]
    assert after["lines"][0]["reviews"][0]["remaining_quantity"] == "1"
    assert after["lines"][0]["transfers"][0]["statement_id"] == following["id"]
    assert after["context_digest"] != before["context_digest"]
    assert detail(pg, statement["id"])["lines"][0]["quantity"] == "8"


def test_analysis_http_is_csrf_protected_and_leaves_all_statement_tables_unchanged(pg):
    from test_statement_check_analysis import reply

    statement, _, _, feedback = setup_statement(pg, quantity="10")
    facts = context(pg.api, statement, feedback)
    calls = []
    pg.app.state.services.statement_checks.provider = lambda value: calls.append(value) or reply([])
    path = f"/api/v1/statements/{statement['id']}/ai-check"
    body = {"feedback_id": feedback["id"], "context_digest": facts["context_digest"]}
    before = statement_rows(pg)
    denied = pg.api.request("POST", path, json=body, headers={"x-csrf-token": "invalid"})
    assert denied.status_code == 403 and calls == []
    checked = pg.api.request("POST", path, json=body)
    assert checked.status_code == 200 and checked.json()["status"] == "ready"
    assert checked.json()["findings"] == [] and len(calls) == 1
    assert calls[0]["context_digest"] == facts["context_digest"]
    assert statement_rows(pg) == before
