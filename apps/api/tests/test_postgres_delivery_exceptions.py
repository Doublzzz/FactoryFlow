"""Physical returns and canceled balances remain separate from delivered order quantity."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from conftest import API, SYNTHETIC_PASSWORD
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres_deliveries import snapshot
from test_postgres_inventory import make_order, ok, opening, send, shipment, stock, void_delivery
from test_postgres_materials import create_material
from test_postgres_statements import draft


def sample(pg):
    material = create_material(pg)
    opening(pg, material, "12")
    order = make_order(pg, [material], quantity="10")
    original = send(pg, order, ["8"])
    return material, order, original


def change(order, **options):
    return {
        "order_line_id": order["lines"][0]["id"],
        "quantity": "2",
        "business_date": "2026-10-28",
        "reason": "Synthetic agreement",
        **options,
    }


def reverse(pg, action, **options):
    return pg.api.command(
        f"/api/v1/fulfillment-adjustments/{action['id']}/reverse",
        {"reason": "Synthetic correction", "business_date": "2026-10-29", **options},
    )


def order_view(pg, order):
    return ok(pg.api.request("GET", f"/api/v1/orders/{order['id']}"))


def test_short_close_not_delivery_and_reopen_once(pg):
    material, order, delivery = sample(pg)
    endpoint = f"/api/v1/orders/{order['id']}/short-closures"
    key = uuid4()
    body = change(order, expected_version=2)
    action = ok(pg.api.command(endpoint, body, key))
    assert ok(pg.api.command(endpoint, body | {"quantity": "2.0"}, key)) == action
    assert (
        pg.api.command(endpoint, body | {"quantity": "1"}, key).json()["code"]
        == "IDEMPOTENCY_CONFLICT"
    )
    current = order_view(pg, order)
    line = current["lines"][0]
    assert current["version"] == 3
    assert (line["quantity"], line["delivered_quantity"], line["remaining_quantity"]) == (
        "10",
        "8",
        "0",
    )
    assert stock(pg, material)["account"]["balance"] == "4"
    assert pg.api.command("/api/v1/deliveries", shipment(pg, order, ["1"])).status_code == 409
    assert pg.api.command(endpoint, body | {"expected_version": 3}).status_code == 409
    history = ok(pg.api.request("GET", endpoint))
    assert history == [action] and action["reason"] == body["reason"] and action["actor_id"]
    restored = ok(reverse(pg, action))
    assert restored["reversal"]["reason"] == "Synthetic correction"
    assert reverse(pg, action).status_code == 409
    assert order_view(pg, order)["lines"][0]["remaining_quantity"] == "2"
    assert stock(pg, material)["account"]["balance"] == "4"


@pytest.mark.parametrize("restock", [False, True])
def test_customer_return_does_not_rewrite_shipment_or_make_unreceived_cash(pg, restock):
    material, order, delivery = sample(pg)
    endpoint = f"/api/v1/deliveries/{delivery['id']}"
    key = uuid4()
    body = change(order, restock=restock)
    action = ok(pg.api.command(endpoint + "/returns", body, key))
    assert ok(pg.api.command(endpoint + "/returns", body | {"quantity": "2.0"}, key)) == action
    assert (
        pg.api.command(endpoint + "/returns", body | {"quantity": "1"}, key).json()["code"]
        == "IDEMPOTENCY_CONFLICT"
    )
    assert ok(pg.api.request("GET", endpoint + "/returns")) == [action]
    assert stock(pg, material)["account"]["balance"] == ("6" if restock else "4")
    assert order_view(pg, order)["lines"][0]["delivered_quantity"] == "8"
    assert (
        pg.api.command(endpoint + "/void", {"expected_version": 1, "reason": "Synthetic"}).json()[
            "code"
        ]
        == "DELIVERY_HAS_RETURNS"
    )
    assert pg.api.command(endpoint + "/returns", body | {"quantity": "7"}).status_code == 409
    candidates = ok(
        pg.api.request(
            "GET",
            "/api/v1/statement-candidates",
            params={
                "customer_id": pg.customer_id,
                "period_start": "2026-10-01",
                "period_end": "2026-10-31",
            },
        )
    )
    assert candidates["items"][0]["available_quantity"] == "6"
    assert candidates["items"][0]["quantity"] == "8"
    assert pg.api.command("/api/v1/statements", draft(pg, delivery, "7")).status_code == 409
    ok(pg.api.command("/api/v1/statements", draft(pg, delivery, "6")))
    assert (
        pg.api.command(endpoint + "/returns", body).json()["code"] == "RETURN_HAS_STATEMENT_CLAIMS"
    )
    assert ok(reverse(pg, action))["reversal"]["actor_id"]
    assert stock(pg, material)["account"]["balance"] == "4"
    void_delivery(pg, delivery)
    assert stock(pg, material)["account"]["balance"] == "12"


def test_restock_reversal_must_not_consume_goods_already_dispatched(pg):
    material, order, delivery = sample(pg)
    action = ok(
        pg.api.command(f"/api/v1/deliveries/{delivery['id']}/returns", change(order, restock=True))
    )
    other = make_order(pg, [material])
    send(pg, other, ["6"])
    assert reverse(pg, action).status_code == 409
    assert stock(pg, material)["account"]["balance"] == "0"


@pytest.mark.parametrize("closing", [True, False])
def test_competing_actions_ledger_integrity_actor_and_late_failure(pg, closing):
    material, order, delivery = sample(pg)
    if closing:
        url = f"/api/v1/orders/{order['id']}/short-closures"
        body = change(order, expected_version=2)
    else:
        url = f"/api/v1/deliveries/{delivery['id']}/returns"
        body = change(order, quantity="6", restock=True)
    pg.runtime.identity.add_user(pg.actor, "synthetic-viewer", SYNTHETIC_PASSWORD, "viewer")
    viewer = API(pg.app)
    viewer.login("synthetic-viewer")
    assert viewer.command(url, body).status_code == 403
    assert pg.api.command(url, body | {"quantity": "0.5"}).status_code == 422
    assert pg.api.command(url, body | {"order_line_id": str(uuid4())}).status_code in {404, 409}
    with pg.owner.begin() as conn:
        conn.execute(
            text(
                """CREATE FUNCTION fail_adjustment() RETURNS trigger LANGUAGE plpgsql AS $$
                 BEGIN RAISE EXCEPTION 'synthetic failure'; END; $$;
                 CREATE TRIGGER synthetic_failure BEFORE INSERT ON command_results
                 FOR EACH ROW EXECUTE FUNCTION fail_adjustment()"""
            )
        )
    before = snapshot(pg)
    assert pg.api.command(url, body).status_code == 503
    assert snapshot(pg) == before and ok(pg.api.request("GET", url)) == []
    assert stock(pg, material)["account"]["balance"] == "4"
    with pg.owner.begin() as conn:
        conn.execute(text("DROP TRIGGER synthetic_failure ON command_results"))
    barrier = Barrier(2)

    def run(_):
        api = API(pg.app)
        api.login()
        barrier.wait(timeout=12)
        return api.command(url, body).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, range(2))) == [200, 409]
    action = ok(pg.api.request("GET", url))[0]
    for sql in [
        "UPDATE fulfillment_adjustments SET quantity=0",
        "DELETE FROM fulfillment_adjustments",
        "UPDATE order_lines SET short_closed_quantity=1",
    ]:
        with pytest.raises(DBAPIError), pg.owner.begin() as conn:
            conn.execute(text(sql))
    assert reverse(pg, action, business_date="2026-10-21").status_code in {409, 422}
    ok(reverse(pg, action))
    with pytest.raises(DBAPIError), pg.owner.begin() as conn:
        conn.execute(text("DELETE FROM fulfillment_reversals"))
