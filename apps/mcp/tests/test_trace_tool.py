"""Trace a synthetic workbook back to the selected customer, without disclosing other replies."""

import asyncio
import json
from uuid import UUID

import httpx
from mcp import Client
from test_queries_recovery import server

CUSTOMER, DELIVERY, LINE, APPROVAL, FEEDBACK, OCT, NOV, ALLOCATION, OTHER = [
    str(UUID(int=n)) for n in range(1, 10)
]
DIGEST = "d" * 64
SOURCE = {
    "delivery_id": DELIVERY,
    "order_line_id": LINE,
    "source": {
        "customer_id": CUSTOMER,
        "delivery_id": DELIVERY,
        "order_line_id": LINE,
        "order_number": "SYN-REF-A",
        "line_number": 3,
        "description": "Synthetic item",
        "quantity": "100",
        "source_unit": "PCS",
        "currency": "CNY",
        "unknown": "SECRET",
    },
}
SUMMARY = {
    **SOURCE,
    "approved_quantity": "90",
    "returned_quantity": "0",
    "pending_quantity": "0",
    "settled_quantity": "90",
    "reserved_quantity": "0",
    "available_quantity": "0",
    "review_quantity": "10",
    "statements": [
        {
            "id": k,
            "customer_id": CUSTOMER,
            "period_start": date + "-01",
            "period_end": date + "-28",
            "currency": "CNY",
            "note": "SECRET",
        }
        for k, date in [(OCT, "2026-10"), (NOV, "2026-11")]
    ],
    "lifecycle": {
        "approvals": [
            {
                "id": APPROVAL,
                "statement_id": OCT,
                "customer_id": CUSTOMER,
                "delivery_id": DELIVERY,
                "order_line_id": LINE,
                "quantity": "90",
                "feedback_id": FEEDBACK,
                "correction": None,
            }
        ],
        "allocations": [
            {
                "id": ALLOCATION,
                "approval_id": APPROVAL,
                "statement_id": NOV,
                "customer_id": CUSTOMER,
                "quantity": "30",
                "status": "settled",
                "reason": "SECRET",
            }
        ],
        "evidence": [
            {
                "id": FEEDBACK,
                "statement_id": OCT,
                "customer_id": CUSTOMER,
                "kind": "feedback",
                "note": "SECRET",
                "filename": "SECRET",
                "occurred_on": "2026-10-29",
            }
        ],
    },
    "allocation_amounts": {ALLOCATION: "300.00"},
}


def call(params, items=None, record=None):
    calls = []

    def handler(request):
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"user": {"role": "viewer"}})
        assert request.method == "GET"
        assert request.url.params["customer_id"] == CUSTOMER
        calls.append(str(request.url))
        if request.url.path == "/api/v1/statement-trace":
            return httpx.Response(200, json={"items": [SOURCE] if items is None else items})
        assert request.url.path == "/api/v1/statement-trace/source"
        assert request.url.params["delivery_id"] == DELIVERY
        assert request.url.params["order_line_id"] == LINE
        return httpx.Response(200, json=record or SUMMARY)

    async def run():
        async with Client(server(handler)) as client:
            return await client.call_tool(
                "factoryflow_statement_trace", {"customer_id": CUSTOMER, **params}
            )

    return asyncio.run(run()), calls


def test_original_hash_returns_only_linked_feedback_references_and_period_amounts():
    response, calls = call({"file_sha256": DIGEST})
    assert not response.is_error
    data = response.structured_content
    assert data["dataset"] == "synthetic" and data["status"] == "matched"
    assert len(calls) == 2 and "file_sha256=" + DIGEST in calls[0]
    assert (
        data["summary"]["review_quantity"] == "10" and data["summary"]["settled_quantity"] == "90"
    )
    assert (
        data["feedback"][0]["statement_id"] == OCT
        and data["feedback"][0]["feedback_id"] == FEEDBACK
    )
    assert (
        data["allocations"][0]["quantity"] == "30" and data["allocations"][0]["amount"] == "300.00"
    )
    assert data["allocations"][0]["period_start"] == "2026-11-01"
    assert "SECRET" not in json.dumps(data)
    exact, calls = call({"query": data["items"][0]["reference"]})
    assert exact.structured_content == data and "query=FF" in calls[0]


def test_trace_never_picks_a_row_or_mixes_identifiers_and_rejects_other_customers():
    res, calls = call({"query": "SYN-old"}, items=[])
    assert not res.is_error and res.structured_content["status"] == "no_match" and len(calls) == 1
    other = {
        **SOURCE,
        "order_line_id": OTHER,
        "source": {**SOURCE["source"], "order_line_id": OTHER},
    }
    res, calls = call({"query": "SYN-old"}, items=[SOURCE, other])
    assert res.structured_content["status"] == "choose_source" and len(calls) == 1
    assert len(res.structured_content["items"]) == 2 and "SECRET" not in json.dumps(
        res.structured_content
    )
    for bad in (
        {},
        {"query": " "},
        {"file_sha256": "XYZ"},
        {"file_sha256": DIGEST, "query": "ignored"},
    ):
        res, calls = call(bad)
        assert res.is_error and not calls
    for bad in (
        {**SUMMARY, "source": {**SOURCE["source"], "customer_id": OTHER}},
        {**SUMMARY, "order_line_id": OTHER},
        {**SUMMARY, "settled_quantity": 90.0},
        {**SUMMARY, "review_quantity": "NaN"},
        {**SUMMARY, "lifecycle": {**SUMMARY["lifecycle"], "evidence": []}},
        {
            **SUMMARY,
            "lifecycle": {
                **SUMMARY["lifecycle"],
                "approvals": [{**SUMMARY["lifecycle"]["approvals"][0], "customer_id": OTHER}],
            },
        },
    ):
        res, calls = call({"query": "SYN-REF-A"}, record=bad)
        assert res.is_error
        assert "SECRET" not in str(res.content)
