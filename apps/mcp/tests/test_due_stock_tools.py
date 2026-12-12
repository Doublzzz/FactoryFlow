import asyncio
from copy import deepcopy

import httpx
from mcp import Client
from test_queries_recovery import DETAIL, server

from factoryflow_mcp.delivery_stock import delivery_stock


def row(identifier, quantity, material="synthetic-material", unit="PCS"):
    return {
        "id": identifier,
        "order_id": "synthetic-order-" + identifier,
        "order_number": "SYN-" + identifier,
        "customer_id": "synthetic-customer-" + identifier,
        "customer_name": "Synthetic customer " + identifier,
        "source_unit": unit,
        "version": 3,
        "line_number": 1,
        "remaining_quantity": quantity,
        "canonical_unit": unit,
        "due_date": "2026-12-12",
        "material_id": material,
        "description": "Synthetic part",
    }


class ReadAPI:
    def __init__(self):
        self.requested = []

    def open_orders(self, **kwargs):
        assert kwargs["due_on"] == "2026-12-12"
        if kwargs["cursor"] is None:
            return {
                "items": [row("1", "360"), row("3", "5", None)],
                "next_cursor": "synthetic-page-2",
            }
        return {
            "items": [
                row("2", "240"),
                row("4", "4", "unopened"),
                row("5", "2", "wrong-unit", "KG"),
            ],
            "next_cursor": None,
        }

    def inventory(self, material_id):
        self.requested.append(material_id)
        account = (
            None
            if material_id == "unopened"
            else {
                "material_id": material_id,
                "canonical_unit": "PCS",
                "balance": "500",
                "version": 7,
                "has_skipped": False,
                "negative_balance": False,
                "needs_review": False,
            }
        )
        return {"items": [{"account": account}]}


def test_exact_date_aggregates_all_order_pages_before_comparing_shared_stock():
    api = ReadAPI()
    result = delivery_stock(api, "2026-12-12")
    first, unknown, mismatch = result["items"]
    assert first["required_quantity"] == "600"
    assert first["shortage"] == "100" and first["status"] == "shortage"
    assert [line["remaining_quantity"] for line in first["lines"]] == ["360", "240"]
    assert first["account"]["version"] == 7
    assert [r["customer_name"] for r in first["lines"]] == [
        "Synthetic customer 1",
        "Synthetic customer 2",
    ]
    assert result["unlinked"][0]["source_unit"] == "PCS"
    assert unknown["status"] == "unknown" and unknown["shortage"] is None
    assert mismatch["status"] == "unit_mismatch" and mismatch["shortage"] is None
    assert result["unlinked"][0]["stock"] is None
    assert api.requested.count("synthetic-material") == 1


def test_proposal_has_current_version_and_before_date_and_cannot_write():
    detail = deepcopy(DETAIL)
    detail["lines"][0]["due_date"] = "2026-12-15"
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"user": {"role": "viewer"}})
        assert request.method == "GET"
        return httpx.Response(200, json=detail)

    async def run():
        async with Client(server(handler)) as client:
            result = await client.call_tool(
                "factoryflow_propose_order_change",
                {
                    "order_id": detail["id"],
                    "changes": [{"line_id": detail["lines"][0]["id"], "due_date": "2026-12-22"}],
                },
            )
            assert not result.is_error
            proposal = result.structured_content
            assert proposal["status"] == "proposal_only"
            assert proposal["review_url"].startswith("http://127.0.0.1:18123/#order-amendment=")
            assert proposal["expected_version"] == detail["version"]
            assert proposal["lines"][0]["before_due_date"] == "2026-12-15"
            assert proposal["lines"][0]["due_date"] == "2026-12-22"

    asyncio.run(run())
    assert len(requests) == 2


def test_mixed_change_keeps_other_dates_and_requires_separate_human_confirmation():
    import json
    from urllib.parse import unquote, urlsplit

    detail = deepcopy(DETAIL)
    first, second = detail["lines"]
    first.update(
        due_date="2026-12-20",
        delivered_quantity="1",
        short_closed_quantity="1",
        remaining_quantity="1",
    )
    second["due_date"] = "2026-12-24"
    reads = []

    def handler(request):
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"user": {"role": "viewer"}})
        reads.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json=detail)

    async def run():
        async with Client(server(handler)) as client:

            async def propose(changes):
                return await client.call_tool(
                    "factoryflow_propose_order_change",
                    {"order_id": detail["id"], "changes": changes},
                )

            change = {"line_id": first["id"], "quantity": "2.000"}
            result = await propose(
                [change, {"line_id": second["id"], "quantity": "1.375", "due_date": "2026-12-22"}]
            )
            assert not result.is_error
            view = result.structured_content
            order = json.loads(unquote(urlsplit(view["review_url"]).fragment.split("=", 1)[1]))
            assert view["status"] == "proposal_only" and order["lines"] == view["lines"]
            assert view["dataset"] == "synthetic"
            assert view["lines"][0]["before_quantity"] == "3"
            assert view["lines"][0]["quantity"] == "2"
            assert view["lines"][0]["due_date"] == "2026-12-20"
            assert view["lines"][1]["before_due_date"] == "2026-12-24"
            assert view["lines"][1]["due_date"] == "2026-12-22"
            assert view["lines"][1]["quantity"] == "1.375"
            assert "customer_name" not in order and "human_confirmation" not in order
            assert "Synthetic" not in json.dumps(order)
            remove = await propose([{"line_id": first["id"], "due_date": None}])
            assert not remove.is_error and remove.structured_content["lines"][0]["due_date"] is None
            for bad in (
                [change, change],
                [],
                [{"line_id": first["id"]}],
                [{"line_id": second["id"], "due_date": "2026-02-30"}],
                [{"line_id": first["id"], "human_confirmation": True, "quantity": "4"}],
                [{"line_id": detail["id"], "quantity": "4"}],
                *[[dict(change, quantity=q)] for q in ("1", "2.2", "1e3", "-1", "3", 3.1)],
            ):
                assert (await propose(bad)).is_error, bad

    asyncio.run(run())
    assert reads and set(reads) == {"GET"}
