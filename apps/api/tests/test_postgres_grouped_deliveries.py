"""One physical delivery can span multiple orders, but never customers or source identities."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import pytest
from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres_deliveries import delivery_body, snapshot
from test_postgres_orders import confirm
from test_postgres_statements import draft


def grouped(pg):
    body = delivery_body(pg)
    body["lines"] = body["lines"][:1]
    other = confirm(pg, number="SYN-SECOND")
    order = pg.api.request("GET", f"/api/v1/orders/{other['order_id']}").json()
    body["additional_orders"] = [
        {
            "order_id": order["id"],
            "revision_id": order["revision_id"],
            "expected_version": order["version"],
            "lines": [{"order_line_id": order["lines"][0]["id"], "quantity": "0.25"}],
        }
    ]
    return body


def test_group_history_both_order_filters_print_and_statement(pg):
    body = grouped(pg)
    key = uuid4()
    result = pg.api.command("/api/v1/deliveries", body, key)
    assert result.status_code == 200, result.text
    delivery = result.json()
    assert delivery["order_id"] is None and delivery["revision_id"] is None
    assert [row["line_number"] for row in delivery["lines"]] == [1, 1]
    assert [row["order_number"] for row in delivery["lines"]] == ["SYN-ORDER-001", "SYN-SECOND"]
    for part, line in zip([body, body["additional_orders"][0]], delivery["lines"], strict=True):
        assert line["order_id"] == part["order_id"] and line["revision_id"] == part["revision_id"]
        hits = pg.api.request("GET", "/api/v1/deliveries", params={"order_id": part["order_id"]})
        assert [row["id"] for row in hits.json()["items"]] == [delivery["id"]]
    page = pg.api.request("GET", f"/api/v1/deliveries/{delivery['id']}/print").text
    for line in delivery["lines"]:
        assert line["order_number"] in page and line["revision_id"] in page
    body["additional_orders"][0]["lines"][0]["quantity"] = "0.250"
    assert pg.api.command("/api/v1/deliveries", body, key).json() == delivery
    changed = deepcopy(body)
    changed["additional_orders"][0]["lines"][0]["quantity"] = "0.1"
    assert (
        pg.api.command("/api/v1/deliveries", changed, key).json()["code"] == "IDEMPOTENCY_CONFLICT"
    )
    candidates = pg.api.request(
        "GET",
        "/api/v1/statement-candidates",
        params={
            "customer_id": pg.customer_id,
            "period_start": "2026-10-01",
            "period_end": "2026-12-31",
        },
    )
    assert candidates.status_code == 200, candidates.text
    assert {
        row["order_line_id"]: (row["order_number"], row["line_number"])
        for row in candidates.json()["items"]
    } == {
        row["order_line_id"]: (row["order_number"], row["line_number"]) for row in delivery["lines"]
    }
    statement = draft(pg, delivery)
    statement["lines"].append(
        {**statement["lines"][0], "order_line_id": delivery["lines"][1]["order_line_id"]}
    )
    made = pg.api.command("/api/v1/statements", statement)
    assert made.status_code == 200, made.text
    assert "SYN-SECOND" in made.text and "SYN-ORDER-001" in made.text
    with pytest.raises(DBAPIError), pg.owner.begin() as conn:
        conn.execute(
            text("UPDATE orders SET status='deleted' WHERE id=:id"),
            {"id": body["additional_orders"][0]["order_id"]},
        )
    voided = pg.api.command(
        f"/api/v1/deliveries/{delivery['id']}/void", {"reason": "Synthetic", "expected_version": 1}
    )
    assert voided.status_code == 200, voided.text
    for line in delivery["lines"]:
        order = pg.api.request("GET", f"/api/v1/orders/{line['order_id']}").json()
        assert order["version"] == 3 and order["lines"][0]["remaining_quantity"] == "1.125"


@pytest.mark.parametrize("problem", ["same", "line", "version", "excess", "late", "other_customer"])
def test_group_no_partial_writes(pg, problem):
    body = grouped(pg)
    extra = body["additional_orders"][0]
    if problem == "same":
        extra.update({field: body[field] for field in ("order_id", "revision_id", "lines")})
    elif problem == "line":
        extra["lines"] = body["lines"]
    elif problem == "version":
        extra["expected_version"] += 1
    elif problem == "excess":
        extra["lines"][0]["quantity"] = "9"
    elif problem == "other_customer":
        from test_postgres_orders import order_body

        other = pg.api.command("/api/v1/customers", {"full_name": "Synthetic Other"}).json()
        r = pg.api.command(
            "/api/v1/orders", order_body(pg, number="SYN-OTHER") | {"customer_id": other["id"]}
        ).json()
        record = pg.api.request("GET", f"/api/v1/orders/{r['order_id']}").json()
        extra.update(order_id=record["id"], revision_id=record["revision_id"])
        extra["lines"][0]["order_line_id"] = record["lines"][0]["id"]
    else:
        with pg.owner.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE command_results ADD CONSTRAINT synthetic_late "
                    "CHECK(command_type <> 'delivery.create')"
                )
            )
    before = snapshot(pg)
    assert pg.api.command("/api/v1/deliveries", body).status_code in {409, 422, 503}
    assert snapshot(pg) == before


def test_concurrent_groups_share_orders_once(pg):
    body = grouped(pg)
    barrier = Barrier(2)

    def run(index):
        local = deepcopy(body)
        if index:
            part = local["additional_orders"][0]
            for key in ("order_id", "revision_id", "expected_version", "lines"):
                part[key], local[key] = local[key], part[key]
        barrier.wait(timeout=10)
        try:
            return pg.runtime.deliveries.create(pg.actor, uuid4(), local)["status"]
        except BusinessError as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == ["VERSION_CONFLICT", "active"]


def test_shared_stock_is_checked_on_total_and_reversed_together(pg):
    from test_postgres_inventory import make_order, opening, shipment, stock, void_delivery
    from test_postgres_materials import create_material

    material = create_material(pg)
    opening(pg, material, "6")
    a, b = [make_order(pg, [material]) for _ in range(2)]
    other = shipment(pg, b, ["5"])
    part = {key: other[key] for key in ("order_id", "revision_id", "expected_version", "lines")}
    body = shipment(pg, a, ["3"], additional_orders=[part])
    before = snapshot(pg)
    assert pg.api.command("/api/v1/deliveries", body).json()["code"] == "INVENTORY_SHORTAGE"
    assert snapshot(pg) == before and stock(pg, material)["account"]["balance"] == "6"
    body["confirm_inventory_shortage"] = True
    result = pg.api.command("/api/v1/deliveries", body)
    assert result.status_code == 200, result.text
    assert stock(pg, material)["account"]["balance"] == "-2"
    void_delivery(pg, result.json())
    assert stock(pg, material)["account"]["balance"] == "6"
