"""The new tool is read-only and validates the entire bounded fact projection."""

import asyncio
from copy import deepcopy

import httpx
import pytest
from mcp import Client

from factoryflow_mcp.api import Credentials
from factoryflow_mcp.server import create_server


def uid(number):
    return f"00000000-0000-4000-8000-{number:012d}"


def context():
    source = {
        "delivery_id": uid(4),
        "order_line_id": uid(5),
        "order_id": uid(6),
        "revision_id": uid(7),
        "customer_id": uid(2),
        "delivery_date": "2026-11-02",
        "order_number": "SYN-A",
        "line_number": 1,
        "description": "Synthetic A",
        "item_code": "SYN-A",
        "item_name": "Synthetic A",
        "specification": None,
        "quantity": "10",
        "source_unit": "PCS",
        "canonical_unit": "PCS",
        "quantity_policy": {
            "mode": "INTEGER_ONLY",
            "canonical_unit": "PCS",
            "warning_codes": [],
            "version": "v1",
        },
        "source_unit_price": "2.50",
        "source_amount": None,
        "currency": "CNY",
    }
    return {
        "kind": "context",
        "schema_version": "statement-check-context-v1",
        "statement": {
            "id": uid(1),
            "customer_id": uid(2),
            "customer_name": "Synthetic",
            "period_start": "2026-11-01",
            "period_end": "2026-11-30",
            "currency": "CNY",
            "status": "draft",
            "version": 1,
        },
        "feedback": {
            "id": uid(3),
            "statement_id": uid(1),
            "statement_version": 1,
            "occurred_on": "2026-11-03",
            "note": "SYN-A 这批实收 8 PCS",
            "has_attachment": False,
            "has_text": True,
        },
        "feedback_current": True,
        "lines": [
            {
                "source_ref": f"{uid(4)}/{uid(5)}",
                "source": source,
                "draft_quantity": "10",
                "unit_price": "2.50",
                "status": "included",
                "external_document_number": "",
                "approvals": [],
                "reviews": [],
                "allocations": [],
                "transfers": [],
                "can_review": True,
            }
        ],
        "calculation": {
            "priced_subtotal": "25.00",
            "tax_base": "25.00",
            "tax_amount": "0",
            "total": "25.00",
            "warnings": [],
        },
        "limitations": ["TEXT_ONLY", "PAYMENT_NOT_RECORDED"],
        "context_digest": "a" * 64,
        "read_at": "2026-11-17T10:00:00+00:00",
    }


def call(value, args=None, status=200):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"user": {"role": "viewer"}})
        assert request.method == "GET"
        assert request.url.path == f"/api/v1/statements/{uid(1)}/check-context"
        return httpx.Response(status, json=value)

    server = create_server(
        Credentials("http://127.0.0.1:18123", "synthetic", "synthetic-password", "synthetic"),
        transport=httpx.MockTransport(handler),
    )

    async def run():
        async with Client(server) as client:
            result = await client.call_tool(
                "factoryflow_statement_check_context",
                args
                or {
                    "statement_id": uid(1),
                    "feedback_id": uid(3),
                },
            )
            return result

    return asyncio.run(run()), calls


def test_tool_preserves_exact_facts_and_digest_with_viewer_reads_only():
    original = context()
    result, calls = call(original)
    assert not result.is_error
    actual = result.structured_content
    assert actual["context"] == original
    assert actual["dataset"] == "synthetic"
    assert calls[-1].url.params["feedback_id"] == uid(3)
    assert [request.method for request in calls] == ["POST", "GET"]


def test_feedback_choices_preserve_selection_and_pagination():
    facts = context()
    page = {
        "kind": "feedback_choices",
        "statement_id": uid(1),
        "statement_version": 1,
        "items": [facts["feedback"]],
        "next_cursor": uid(3),
        "complete": False,
    }
    result, calls = call(page, {"statement_id": uid(1), "cursor": uid(3), "limit": 1})
    assert not result.is_error and result.structured_content["context"] == page
    assert calls[-1].url.params["cursor"] == uid(3)


@pytest.mark.parametrize(
    "field,value",
    [
        ("draft_quantity", 10),
        ("unit_price", "NaN"),
        ("can_review", "true"),
        ("source_ref", "wrong"),
        ("approvals", [{"quantity": 4}]),
        ("reviews", [{"quantity": "2"}]),
        ("allocations", [{"quantity": "2"}]),
        ("transfers", [{"quantity": "2"}]),
    ],
)
def test_malformed_nested_facts_fail_closed(field, value):
    facts = deepcopy(context())
    facts["lines"][0][field] = value
    result, _ = call(facts)
    assert result.is_error and "INVALID_UPSTREAM_RESPONSE" in str(result.content)


def test_foreign_context_and_missing_feedback_are_rejected():
    for mutate in (
        lambda facts: facts["feedback"].update(statement_id=uid(8)),
        lambda facts: facts["statement"].update(id=uid(8)),
        lambda facts: facts["feedback"].update(id=uid(8)),
        lambda facts: facts["lines"][0]["source"].update(customer_id=uid(8)),
        lambda facts: facts["lines"][0]["source"].update(quantity=1.5),
        lambda facts: facts.pop("feedback"),
    ):
        facts = context()
        mutate(facts)
        result, _ = call(facts)
        assert result.is_error and "INVALID_UPSTREAM_RESPONSE" in str(result.content)


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"code": "STATEMENT_NOT_FOUND"}, "STATEMENT_NOT_FOUND"),
        ({"code": "STATEMENT_LIFECYCLE_NOT_FOUND"}, "FEEDBACK_NOT_FOUND"),
        ({"detail": "Not Found"}, "QUERY_ENDPOINT_UNAVAILABLE"),
    ],
)
def test_missing_statement_is_distinct_from_missing_server_endpoint(body, expected):
    result, _ = call(body, status=404)
    assert result.is_error and expected in str(result.content)
