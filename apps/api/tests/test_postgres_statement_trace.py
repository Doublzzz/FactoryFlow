"""Synthetic read-only trace through retained feedback and cross-period settlement."""

import base64
import hashlib
from dataclasses import replace
from io import BytesIO
from uuid import uuid4

import pytest
from conftest import API
from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.statements.adapters.trace_repository import StatementTraceRepository
from openpyxl import load_workbook
from test_postgres_grouped_deliveries import grouped
from test_postgres_statement_lifecycle import (
    approve,
    blank,
    command,
    detail,
    reserve,
    settle,
    setup_statement,
)
from test_postgres_statements import draft


def lookup(pg, query, customer=None):
    response = pg.api.request(
        "GET",
        "/api/v1/statement-trace",
        params={
            "customer_id": customer or pg.customer_id,
            "query": query,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


def trace(pg, source, customer=None):
    return pg.api.request(
        "GET",
        "/api/v1/statement-trace/source",
        params={
            "customer_id": customer or pg.customer_id,
            **source,
        },
    )


def test_trace_amounts_are_scoped_to_the_selected_line_of_a_combined_statement(pg):
    delivery = command(pg, "/api/v1/deliveries", grouped(pg))
    sources = [
        {"delivery_id": delivery["id"], "order_line_id": line["order_line_id"]}
        for line in delivery["lines"]
    ]
    quantities = ["0.125", "0.25"]
    body = draft(pg, delivery)
    body["lines"] = [
        {**source, "unit_price": "10", "quantity": quantity, "reason": "Synthetic"}
        for source, quantity in zip(sources, quantities, strict=True)
    ]
    statement = command(pg, "/api/v1/statements", body)
    path = f"/api/v1/statements/{statement['id']}"
    export = command(pg, path + "/exports", {"expected_version": 1})
    generated = pg.api.request("POST", f"/api/v1/statement-exports/{export['id']}/generate")
    assert generated.status_code == 200 and generated.json()["status"] == "ready"
    contact = {"person": "Synthetic", "occurred_on": "2026-10-02", "note": "Both rows"}
    sent = command(
        pg, path + "/sent", {**contact, "expected_version": 1, "export_id": export["id"]}
    )
    feedback = command(pg, path + "/feedback", contact)
    allocations = []
    for source, quantity in zip(sources, quantities, strict=True):
        approval = approve(pg, statement, source, sent, feedback, quantity)
        allocations.append(reserve(pg, statement, approval, quantity))
    settle(pg, statement)

    for source, allocation, amount in zip(sources, allocations, ["1.25", "2.50"], strict=True):
        result = trace(pg, source)
        assert result.status_code == 200, result.text
        data = result.json()
        assert [r["id"] for r in data["lifecycle"]["allocations"]] == [allocation["id"]]
        assert data["allocation_amounts"] == {allocation["id"]: amount}


def test_trace_two_periods_feedback_attachment_and_excel_index(pg):
    first, source, sent, _ = setup_statement(pg)
    feedback = command(
        pg,
        f"/api/v1/statements/{first['id']}/feedback",
        {
            "person": "Synthetic contact",
            "occurred_on": "2026-10-03",
            "note": "Synthetic original: accept 90; remaining 10 disputed",
            "filename": "synthetic-reply.pdf",
            "media_type": "application/pdf",
            "content_base64": base64.b64encode(b"%PDF-Synthetic-only").decode(),
        },
    )
    approval = approve(pg, first, source, sent, feedback)
    command(
        pg,
        f"/api/v1/statements/{first['id']}/review",
        {
            "expected_version": detail(pg, first["id"])["version"],
            **source,
            "quantity": "10",
            "reason": "Synthetic customer disputes 10",
        },
    )
    reserve(pg, first, approval, "60")
    settle(pg, first)
    second = blank(pg, "2026-11-01", "2026-11-30")
    body = {
        "expected_version": approval["version"],
        "target_start": "2026-11-01",
        "target_end": "2026-11-30",
        "reason": "Synthetic next period",
    }
    preview = command(pg, f"/api/v1/statement-approvals/{approval['id']}/defer-preview", body)
    approval = command(
        pg,
        f"/api/v1/statement-approvals/{approval['id']}/defer",
        body | {"preview_token": preview["token"]},
    )
    allocation = reserve(pg, second, approval, "30")
    final = settle(pg, second)
    export = command(
        pg, f"/api/v1/statements/{second['id']}/exports", {"expected_version": final["version"]}
    )
    generated = pg.api.request("POST", f"/api/v1/statement-exports/{export['id']}/generate")
    assert generated.status_code == 200 and generated.json()["status"] == "ready", generated.text
    for query in (
        export["id"],
        f"导出编号：{export['id']}    模板：标准",
        first["id"],
        source["delivery_id"],
        allocation["id"],
        f"FF:{source['delivery_id']}:{source['order_line_id']}",
    ):
        found = lookup(pg, query)
        assert len(found) == 1 and found[0]["delivery_id"] == source["delivery_id"]
    response = trace(pg, source)
    assert response.status_code == 200, response.text
    result = response.json()
    assert [
        result[k]
        for k in (
            "approved_quantity",
            "settled_quantity",
            "available_quantity",
            "reserved_quantity",
            "review_quantity",
        )
    ] == ["90", "90", "0", "0", "10"]
    assert sorted(
        a["quantity"] for a in result["lifecycle"]["allocations"] if a["status"] == "settled"
    ) == ["30", "60"]
    assert sorted(result["allocation_amounts"].values()) == ["300.00", "600.00"]
    retained = next(e for e in result["lifecycle"]["evidence"] if e["id"] == feedback["id"])
    assert retained["note"] == feedback["note"] and retained["filename"] == "synthetic-reply.pdf"
    downloaded = pg.api.request("GET", f"/api/v1/statement-evidence/{feedback['id']}/file")
    assert downloaded.content == b"%PDF-Synthetic-only"
    assert {s["id"] for s in result["statements"]} == {first["id"], second["id"]}
    assert len(result["lifecycle"]["history"]) >= 5
    file_response = pg.api.request("GET", f"/api/v1/statement-exports/{export['id']}/file")
    assert file_response.status_code == 200, file_response.text
    # Select the actual November Excel in the browser. Its raw bytes never need uploading.
    digest = hashlib.sha256(file_response.content).hexdigest()
    params = {"customer_id": pg.customer_id, "file_sha256": digest}

    def by_file(**extra):
        return pg.api.request("GET", "/api/v1/statement-trace", params=params | extra)

    found = by_file()
    assert found.status_code == 200, found.text
    assert found.json()["items"] == lookup(pg, export["id"])
    other = command(pg, "/api/v1/customers", {"full_name": "Synthetic other export owner"})
    assert by_file(customer_id=other["id"]).json()["items"] == []
    assert (
        by_file(file_sha256=hashlib.sha256(file_response.content + b"x").hexdigest()).json()[
            "items"
        ]
        == []
    )
    assert by_file(file_sha256="invalid").status_code == 422
    assert by_file(query=export["id"]).status_code == 422
    assert API(pg.app).request("GET", "/api/v1/statement-trace", params=params).status_code == 401
    with pg.owner.connect() as conn:
        assert (
            StatementTraceRepository(conn).sources(
                replace(pg.actor, organization_id=uuid4()), pg.customer_id, file_sha256=digest
            )
            == []
        )
    workbook = load_workbook(BytesIO(file_response.content))
    index = workbook["FF回查"]
    assert index["B2"].value == export["id"]
    assert index["A4"].value == f"FF:{source['delivery_id']}:{source['order_line_id']}"


def save_number(pg, statement, number):
    current = detail(pg, statement["id"])
    body = {
        k: current[k]
        for k in (
            "customer_id",
            "currency",
            "period_start",
            "period_end",
            "tax_mode",
            "tax_rate",
            "adjustments",
        )
    }
    body["lines"] = [
        {k: line[k] for k in ("delivery_id", "order_line_id", "quantity", "unit_price", "reason")}
        | {"external_document_number": number}
        for line in current["lines"]
    ]
    body["expected_version"] = current["version"]
    response = pg.api.request(
        "POST",
        f"/api/v1/statements/{statement['id']}/save",
        json=body,
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text


def test_legacy_number_history_ambiguity_and_customer_isolation(pg):
    first, source, _, _ = setup_statement(pg)
    save_number(pg, first, "SYN-OLD-TEXT")
    save_number(pg, first, "SYN-NEW-TEXT")
    assert len(lookup(pg, "syn-old-text")) == 1
    second, _, _, _ = setup_statement(pg, start="2026-10-02")
    save_number(pg, second, "SYN-OLD-TEXT")
    assert len(lookup(pg, "SYN-OLD-TEXT")) == 2
    customer = command(pg, "/api/v1/customers", {"full_name": "Synthetic other customer"})
    assert lookup(pg, "SYN-OLD-TEXT", customer["id"]) == []
    assert trace(pg, source, customer["id"]).status_code == 404


def test_trace_organization_and_authentication_boundaries(pg):
    statement, source, _, _ = setup_statement(pg)
    foreign = replace(pg.actor, organization_id=uuid4())
    with pytest.raises(BusinessError):
        pg.runtime.statement_lifecycle.trace_search(foreign, pg.customer_id, statement["id"])
    with pytest.raises(BusinessError):
        pg.runtime.statement_lifecycle.trace_source(
            foreign,
            pg.customer_id,
            **{"delivery": source["delivery_id"], "line": source["order_line_id"]},
        )
    with pg.owner.connect() as connection:
        assert (
            StatementTraceRepository(connection).sources(
                foreign, pg.customer_id, query=statement["id"]
            )
            == []
        )
    params = {"customer_id": pg.customer_id, "query": statement["id"]}
    anonymous = API(pg.api.app)
    assert anonymous.request("GET", "/api/v1/statement-trace", params=params).status_code == 401


def test_trace_correction_keeps_original_and_effective_amounts_without_writes(pg):
    statement, source, sent, feedback = setup_statement(pg)
    approval = approve(pg, statement, source, sent, feedback, "100")
    allocation = reserve(pg, statement, approval, "100")
    first = settle(pg, statement)
    body = {
        "expected_version": first["version"],
        "allocation_id": allocation["id"],
        "quantity": "90",
        "unit_price": "10",
        "disposition": "review",
        "evidence_id": feedback["id"],
        "cause": "entry_error",
        "no_downstream_effects": True,
        "reason": "Synthetic correction to ninety",
    }
    preview = command(pg, f"/api/v1/statements/{statement['id']}/correction-preview", body)
    command(
        pg,
        f"/api/v1/statements/{statement['id']}/correct",
        body | {"preview_token": preview["token"]},
    )
    from sqlalchemy import text

    def counts():
        with pg.owner.connect() as connection:
            return tuple(
                connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                for table in (
                    "statement_events",
                    "statement_lifecycle_events",
                    "statement_evidence",
                    "command_results",
                )
            )

    before = counts()
    result = trace(pg, source)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["approved_quantity"] == data["settled_quantity"] == "90"
    assert data["review_quantity"] == "10" and data["pending_quantity"] == "0"
    assert data["allocation_amounts"][allocation["id"]] == "1000.00"
    active = next(a for a in data["lifecycle"]["allocations"] if a["status"] == "settled")
    assert data["allocation_amounts"][active["id"]] == "900.00"
    corrected = data["lifecycle"]["approvals"][0]["correction"]
    assert corrected["previous_quantity"] == "100" and corrected["quantity"] == "90"
    assert corrected["evidence_id"] == feedback["id"]
    assert lookup(pg, "SYN-missing-number") == []
    assert lookup(pg, "' OR 1=1 --") == []
    assert counts() == before
