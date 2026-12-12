"""Synthetic viewer-only HTTP contract for the morning briefing."""

import asyncio
import json
from uuid import UUID

import httpx
import pytest
from mcp import Client
from test_queries_recovery import server

from factoryflow_mcp.api import Credentials, ReadError, ViewerAPI

DAY = "2026-12-12"
PAST = "2026-12-11"
FUTURE = "2026-12-13"
TOOL = "factoryflow_daily_briefing"


def uid(n):
    return str(UUID(int=n))


def material(n):
    return {"id": uid(n), "own_code": f"SYN-{n}", "name": "Synthetic part", "kind": "finished"}


def line(n, due, quantity, part=10, unit="PCS"):
    return {
        "id": uid(100 + n),
        "order_id": uid(200 + n),
        "order_number": f"SYN-{n}",
        "customer_id": uid(300 + n),
        "customer_name": f"Synthetic {n}",
        "line_number": n,
        "version": 2,
        "description": "Synthetic item",
        "due_date": due,
        "remaining_quantity": quantity,
        "source_unit": unit,
        "canonical_unit": unit,
        "material_id": uid(part) if part else None,
        "material": material(part) if part else None,
        "source_amount": "PRIVATE",
    }


def stock(n, balance, **flags):
    return {
        "material": material(n),
        "account": {
            "material_id": uid(n),
            "canonical_unit": "PCS",
            "version": 7,
            "balance": balance,
            "needs_review": False,
            "negative_balance": False,
            "has_skipped": False,
            **flags,
        },
    }


def debt(n, due, remaining, currency="CNY", customer=500):
    return {
        "statement_id": uid(n),
        "customer_id": uid(customer),
        "customer_name": "Same name",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "currency": currency,
        "due_on": due,
        "remaining": remaining,
        # Private/irrelevant fields must never be echoed or used to reconstruct the debt.
        "terms": "PRIVATE",
        "reference": "PRIVATE",
        "entries": [{"reason": "PRIVATE"}],
        "amount": "80.00",
        "received": "30.00",
        "refunded": "10.00",
        "overdue": False,
    }


def page(items, cursor=None):
    return {"items": items, "next_cursor": cursor}


def handler_for(pages, requests):
    def handler(request):
        requests.append(request)
        path, params = request.url.path, request.url.params
        if path == "/api/v1/auth/login":
            assert request.method == "POST"
            return httpx.Response(200, json={"user": {"role": "viewer"}})
        assert request.method == "GET" and params["limit"] == "100"
        if path == "/api/v1/orders/open-lines":
            assert params["status"] == "active" and params["as_of"] == DAY
            assert params["sort"] == "due_date" and params["due_filter"] in {"overdue", "today"}
            key = params["due_filter"]
        elif path == "/api/v1/inventory":
            key = "stock"
        else:
            assert path == "/api/v1/receivables/open"
            assert set(params) <= {"limit", "cursor"}
            key = "unpaid"
        reply = pages.get((key, params.get("cursor")), page([]))
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    return handler


def read(pages, requests=None):
    handler = handler_for(pages, requests if requests is not None else [])
    credentials = Credentials("http://127.0.0.1:18123", "viewer", "synthetic-password")
    with ViewerAPI(credentials, transport=httpx.MockTransport(handler)) as api:
        return api.daily_briefing(DAY)


def test_protocol_multi_page_shared_stock_and_debt_sources_are_separate_and_private():
    requests = []
    pages = {
        ("overdue", None): page([line(1, PAST, "360")]),
        ("today", None): page([line(2, DAY, "140")], "next-order"),
        ("today", "next-order"): page([line(3, DAY, "100")]),
        ("stock", None): page([stock(9, "0")], uid(9)),
        ("stock", uid(9)): page([stock(10, "500")]),
        ("unpaid", None): page([debt(1, PAST, "50.00"), debt(2, DAY, "12.50")], uid(2)),
        ("unpaid", uid(2)): page(
            [
                debt(3, FUTURE, "2.40"),
                debt(4, None, "0.10"),
                debt(5, DAY, "3.00", "USD"),
                debt(6, PAST, "4.00", customer=501),
            ]
        ),
    }

    async def run():
        async with Client(server(handler_for(pages, requests))) as client:
            for invalid in (
                {},
                {"as_of": "20261212"},
                {"as_of": "2026-02-30"},
                {"as_of": "2026-W50-6"},
                {"as_of": DAY + "T00:00:00"},
                {"as_of": 1},
            ):
                assert (await client.call_tool(TOOL, invalid)).is_error
            assert not requests
            result = await client.call_tool(TOOL, {"as_of": DAY})
            assert not result.is_error, result.content
            assert "PRIVATE" not in result.model_dump_json()
            assert "synthetic-password" not in result.model_dump_json()
            return result.structured_content

    view = asyncio.run(run())
    assert view["dataset"] == "synthetic" and view["complete"] and view["as_of"] == DAY
    assert [r["order_number"] for r in view["overdue"]] == ["SYN-1"]
    assert [r["line_number"] for r in view["today"]] == [2, 3]
    assert [r["customer_name"] for r in view["today"]] == ["Synthetic 2", "Synthetic 3"]
    (group,) = view["finished_goods"]
    assert group["balance"] == "500" and group["stock_version"] == 7
    assert group["overdue_required"] == "360" and group["today_required"] == "240"
    assert group["overdue_shortage"] == "0" and group["today_shortage"] == "100"
    assert group["status"] == "shortage" and group["canonical_unit"] == "PCS"
    cny, usd, other = view["receivables"]
    assert cny["remaining"] == "65.00" and cny["by_due"] == {
        "overdue": "50.00",
        "today": "12.50",
        "future": "2.40",
        "unknown": "0.10",
    }
    assert [r["due_status"] for r in cny["statements"]] == ["overdue", "today", "future", "unknown"]
    assert cny["statements"][0]["statement_id"] == uid(1)
    assert usd["currency"] == "USD" and usd["remaining"] == "3.00"
    assert cny["customer_id"] == usd["customer_id"] != other["customer_id"]
    assert other["remaining"] == "4.00" and len(requests) == 8


@pytest.mark.parametrize(
    "balance,overdue,today",
    [("300", "60", "240"), ("500", "0", "100"), ("600", "0", "0"), ("0", "360", "240")],
)
def test_priority_does_not_double_spend_or_subtract_overdue_shortage_again(balance, overdue, today):
    view = read(
        {
            ("overdue", None): page([line(1, PAST, "360")]),
            ("today", None): page([line(2, DAY, "240")]),
            ("stock", None): page([stock(10, balance)]),
        }
    )
    (group,) = view["finished_goods"]
    assert group["overdue_shortage"] == overdue and group["today_shortage"] == today


def test_unknowns_and_decimal_precision():
    view = read(
        {
            ("today", None): page(
                [
                    line(1, DAY, "0.100"),
                    line(2, DAY, "0.201"),
                    line(3, DAY, "5", None),
                    line(4, DAY, "1", 10, "KG"),
                    line(5, DAY, "2", 11),
                    line(6, DAY, "1", 12),
                    line(7, DAY, "1", 13),
                    line(8, DAY, "1", 14),
                    line(9, DAY, "1", 10, None),
                ]
            ),
            ("stock", None): page(
                [
                    stock(10, "0.300"),
                    stock(12, "-3"),
                    stock(13, "5", has_skipped=True),
                    stock(14, "5", needs_review=True),
                ]
            ),
        }
    )
    first, *unknown = view["finished_goods"]
    assert first["today_shortage"] == "0.001"
    assert [r["status"] for r in unknown] == [
        "unit_mismatch",
        "unknown",
        "needs_review",
        "needs_review",
        "needs_review",
    ]
    for group in unknown:
        assert group["today_shortage"] is group["overdue_shortage"] is group["balance"] is None
    assert view["today"][2]["status"] == "unlinked"
    assert view["today"][-1]["status"] == "unit_unknown"


def test_many_customers_use_two_receivable_pages_no_customer_or_inventory_lookup():
    requests = []
    view = read(
        {
            ("unpaid", None): page(
                [debt(i, None, "0.01", customer=i) for i in range(1, 101)], uid(100)
            ),
            ("unpaid", uid(100)): page([debt(101, None, "0.01", customer=101)]),
        },
        requests,
    )
    assert len(view["receivables"]) == 101 and len(requests) == 5
    assert not view["overdue"] and not view["today"] and not view["finished_goods"]


@pytest.mark.parametrize(
    "pages",
    [
        {("today", None): page([line(1, FUTURE, "3")])},
        {("today", None): page([line(1, DAY, "1"), line(1, DAY, "1")])},
        {("today", None): page([line(1, DAY, "NaN")])},
        {("today", None): page([line(1, DAY, "1")]), ("stock", None): page([stock(10, 0.1)])},
        {("unpaid", None): page([debt(1, DAY, "0.00")])},
        {("unpaid", None): page([debt(1, DAY, "1e10")])},
        {("unpaid", None): page([debt(1, DAY, "1.00"), debt(1, DAY, "1.00")])},
        {("unpaid", None): page([debt(1, DAY, "1.00", "EUR")])},
        {
            ("unpaid", None): page([debt(1, DAY, "1.00")], uid(1)),
            ("unpaid", uid(1)): page([], uid(1)),
        },
        {("unpaid", None): {"items": []}},
        {("unpaid", None): httpx.Response(403, text="PRIVATE")},
        {("unpaid", None): httpx.Response(404, text="PRIVATE")},
    ],
)
def test_missing_invalid_or_denied_reads_are_never_a_success(pages):
    with pytest.raises(ReadError) as exc:
        read(pages)
    assert "PRIVATE" not in str(exc.value)


def test_page_budget_is_failure_not_partial_success():
    requests = []
    pages = {
        ("unpaid", uid(n - 1) if n > 1 else None): page([debt(n, DAY, "1.00")], uid(n))
        for n in range(1, 22)
    }
    with pytest.raises(ReadError, match="BRIEFING_QUERY_LIMIT"):
        read(pages, requests)
    assert len(requests) == 23


def test_empty_complete_scope():
    result = read({})
    assert result["complete"] and result["dataset"] == "unspecified"
    assert all(result[key] == [] for key in ("overdue", "today", "finished_goods", "receivables"))
    assert "synthetic-password" not in json.dumps(result)


@pytest.mark.parametrize("account", [None, stock(10, "0", version=0)["account"]])
def test_null_or_unopened_account_is_unknown(account):
    view = read(
        {
            ("today", None): page([line(1, DAY, "5")]),
            ("stock", None): page([{"material": material(10), "account": account}]),
        }
    )
    (group,) = view["finished_goods"]
    assert group["status"] == "unknown" and group["today_shortage"] is None


def test_wrong_keyset_cursor_must_not_skip_outstanding_statements():
    with pytest.raises(ReadError, match="BRIEFING_PAGE_INVALID"):
        read({("unpaid", None): page([debt(1, DAY, "1.00")], uid(3))})


def test_stale_or_denied_endpoint_is_safe_at_mcp_boundary():
    async def run():
        pages = {("unpaid", None): httpx.Response(403, text="PRIVATE")}
        async with Client(server(handler_for(pages, []))) as client:
            result = await client.call_tool(TOOL, {"as_of": DAY})
            assert result.is_error and not result.structured_content
            encoded = result.model_dump_json()
            assert "ACCESS_DENIED" in encoded
            assert "PRIVATE" not in encoded and "synthetic-password" not in encoded

    asyncio.run(run())
