"""Replacing damaged goods is an independent dispatch, never a second sale."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres_deliveries import snapshot
from test_postgres_inventory import make_order, opening, send, stock, void_delivery
from test_postgres_materials import create_material
from test_postgres_statements import draft


def sample(pg):
    material = create_material(pg)
    opening(pg, material, "15")
    order = make_order(pg, [material], quantity="8")
    original = send(pg, order, ["8"])
    return (
        material,
        order,
        original,
        {
            "expected_version": 1,
            "order_line_id": original["lines"][0]["order_line_id"],
            "delivery_date": "2026-10-27",
            "quantity": "2",
            "reason": "Synthetic damage",
        },
    )


def test_independent_replacement_and_reversal(pg):
    material, order, original, body = sample(pg)
    endpoint = f"/api/v1/deliveries/{original['id']}"
    key = uuid4()
    before = pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()
    response = pg.api.command(endpoint + "/replacements", body, key)
    assert response.status_code == 200, response.text
    child = response.json()
    assert (
        child["replaces_delivery_id"] == original["id"]
        and child["replacement_reason"] == body["reason"]
    )
    assert (
        pg.api.command(endpoint + "/replacements", body | {"quantity": "2.0"}, key).json() == child
    )
    assert (
        pg.api.command(endpoint + "/replacements", body | {"quantity": "1"}, key).json()["code"]
        == "IDEMPOTENCY_CONFLICT"
    )
    assert stock(pg, material)["account"]["balance"] == "5"
    assert pg.api.request("GET", f"/api/v1/orders/{order['id']}").json() == before
    url = f"/api/v1/deliveries/{child['id']}"
    assert "补发" in pg.api.request("GET", url + "/print").text
    assert pg.api.command(url + "/replacements", body).status_code == 409
    assert pg.api.command(endpoint + "/replacements", body | {"quantity": "7"}).status_code == 409
    assert pg.api.command("/api/v1/statements", draft(pg, child, "1")).status_code == 409
    reversal = {"expected_version": 1, "reason": "Synthetic mistake"}
    assert (
        pg.api.command(endpoint + "/void", reversal).json()["code"] == "DELIVERY_HAS_REPLACEMENTS"
    )
    assert pg.api.command(url + "/void", reversal).status_code == 409
    assert pg.api.command(endpoint + "/void-replacement", reversal).status_code == 409
    key = uuid4()
    result = pg.api.command(url + "/void-replacement", reversal, key)
    assert result.status_code == 200, result.text
    assert pg.api.command(url + "/void-replacement", reversal, key).json() == result.json()
    assert stock(pg, material)["account"]["balance"] == "7"
    assert pg.api.request("GET", f"/api/v1/orders/{order['id']}").json() == before
    void_delivery(pg, original)
    assert stock(pg, material)["account"]["balance"] == "15"


def test_replacement_races_and_database_parent_guard(pg):
    material, order, original, body = sample(pg)
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=10)
        try:
            return pg.runtime.deliveries.replace(
                pg.actor, uuid4(), UUID(original["id"]), body | {"quantity": "5"}
            )["status"]
        except BusinessError as e:
            return e.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == ["REPLACEMENT_EXCEEDS_SOURCE", "active"]
    assert stock(pg, material)["account"]["balance"] == "2"
    with pytest.raises(DBAPIError), pg.owner.begin() as conn:
        conn.execute(
            text(
                """UPDATE deliveries SET status='void',version=2,
                 void_reason='Synthetic',voided_at=now() WHERE id=:source"""
            ),
            {"source": original["id"]},
        )


@pytest.mark.parametrize(
    "mutation",
    [
        {"quantity": "0.5"},
        {"quantity": "9"},
        {"quantity": "0"},
        {"order_line_id": str(uuid4())},
        {"reason": "   "},
        {"delivery_date": "2026-10-23"},
        {"expected_version": 3},
        {},
    ],
)
def test_reject_bad_replacements_and_roll_back_on_journal_failure(pg, mutation):
    material, order, original, body = sample(pg)
    before = snapshot(pg)
    if not mutation:
        with pg.owner.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE audit_events ADD CONSTRAINT synthetic_late "
                    "CHECK(command_type <> 'delivery.replace')"
                )
            )
    response = pg.api.command(f"/api/v1/deliveries/{original['id']}/replacements", body | mutation)
    if mutation:
        assert response.status_code in {409, 422}, response.text
    else:
        assert response.status_code == 409 and response.json()["code"] == "INTEGRITY_CONFLICT"
    assert snapshot(pg) == before and stock(pg, material)["account"]["balance"] == "7"


@pytest.mark.parametrize(("purpose", "billable"), [("return", "6"), ("exchange", "8")])
def test_physical_return_and_supplement_do_not_decide_the_price(pg, purpose, billable):
    """15 in stock, 8 delivered, 2 quarantined, 2 sent free. Only a credit reduces the bill."""
    material, order, delivery, replacement = sample(pg)
    endpoint = f"/api/v1/deliveries/{delivery['id']}"
    body = {
        "order_line_id": delivery["lines"][0]["order_line_id"],
        "quantity": "2",
        "business_date": "2026-10-26",
        "restock": False,
        "reason": "Synthetic customer instruction",
        "purpose": purpose,
    }
    key = uuid4()
    action = pg.api.command(endpoint + "/returns", body, key)
    assert action.status_code == 200, action.text
    assert action.json()["kind"] == purpose
    assert pg.api.command(endpoint + "/returns", body, key).json() == action.json()
    opposite = "exchange" if purpose == "return" else "return"
    assert (
        pg.api.command(endpoint + "/returns", body | {"purpose": opposite}, key).status_code == 409
    )
    assert (
        pg.api.command(
            endpoint + "/returns", body | {"purpose": opposite, "quantity": "7"}
        ).status_code
        == 409
    )
    child = pg.api.command(endpoint + "/replacements", replacement)
    assert child.status_code == 200, child.text
    detail = pg.api.request("GET", endpoint).json()
    assert detail["replacements"][0]["id"] == child.json()["id"]
    assert detail["replacements"][0]["quantity"] == "2"
    assert detail["replacements"][0]["status"] == "active"
    assert stock(pg, material)["account"]["balance"] == "5"
    assert (
        pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()["lines"][0][
            "remaining_quantity"
        ]
        == "0"
    )
    candidates = pg.api.request(
        "GET",
        "/api/v1/statement-candidates",
        params={
            "customer_id": pg.customer_id,
            "period_start": "2026-10-01",
            "period_end": "2026-10-31",
        },
    ).json()["items"]
    assert [row["available_quantity"] for row in candidates] == [billable]
    assert pg.api.command("/api/v1/statements", draft(pg, delivery, billable)).status_code == 200
    if purpose == "exchange":
        # A fully claimed line can still be physically exchanged without changing its price.
        assert pg.api.command(endpoint + "/returns", body).status_code == 200
        assert (
            pg.api.command(endpoint + "/returns", body | {"purpose": "return"}).status_code == 409
        )
    undo = {"expected_version": 1, "reason": "Synthetic correction"}
    assert (
        pg.api.command(
            f"/api/v1/deliveries/{child.json()['id']}/void-replacement", undo
        ).status_code
        == 200
    )
    assert pg.api.request("GET", endpoint).json()["replacements"][0]["status"] == "void"
    assert pg.api.command(endpoint + "/void", undo).json()["code"] == "DELIVERY_HAS_RETURNS"
