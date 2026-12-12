"""Synthetic per-line schedule, partial-delivery and immutable change-history acceptance."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from conftest import API, ROOT
from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.orders.adapters.repository import OrderRepository
from factoryflow.modules.orders.domain.order import prepare_order
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres_orders import order_body


def scheduled(pg):
    body = order_body(pg)
    body["lines"] = [
        {"description": "Synthetic same part", "quantity": qty, "unit": "PCS", "due_date": due}
        for qty, due in [("360", "2026-12-15"), ("240", "2026-12-22")]
    ]
    result = pg.api.command("/api/v1/orders", body)
    assert result.status_code == 200, result.text
    detail = pg.api.request("GET", f"/api/v1/orders/{result.json()['order_id']}").json()
    return body, detail


def amendment(order, **overrides):
    return {
        "expected_version": order["version"],
        "human_confirmation": True,
        "reason": "Synthetic customer reschedule",
        "customer_words": "Synthetic customer: next week, 400 pieces.",
        "source": "Synthetic message 2026-12-11, sample attachment reference",
        "lines": [
            {"line_id": order["lines"][0]["id"], "quantity": "400", "due_date": "2026-12-19"}
        ],
        **overrides,
    }


def test_two_periods_delivery_amendment_and_void_keep_original_evidence(pg):
    _, order = scheduled(pg)
    path = f"/api/v1/orders/{order['id']}"
    original = pg.api.request("GET", f"/api/v1/documents/{order['revision_id']}/download").content
    delivery = pg.api.command(
        "/api/v1/deliveries",
        {
            "order_id": order["id"],
            "customer_id": pg.customer_id,
            "revision_id": order["revision_id"],
            "expected_version": 1,
            "delivery_date": "2026-12-11",
            "lines": [{"order_line_id": order["lines"][0]["id"], "quantity": "200"}],
        },
    )
    assert delivery.status_code == 200, delivery.text
    current = pg.api.request("GET", path).json()
    assert [row["remaining_quantity"] for row in current["lines"]] == ["160", "240"]
    key, body = uuid4(), amendment(current)
    changed = pg.api.command(path + "/amendments", body, key)
    assert changed.status_code == 200, changed.text
    assert pg.api.command(path + "/amendments", body, key).json() == changed.json()
    conflict = deepcopy(body)
    conflict["lines"][0]["quantity"] = "401"
    assert (
        pg.api.command(path + "/amendments", conflict, key).json()["code"] == "IDEMPOTENCY_CONFLICT"
    )
    evidence = changed.json()
    raw = (
        json.dumps(evidence["content"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()
    assert hashlib.sha256(raw).hexdigest() == evidence["sha256"]
    current = pg.api.request("GET", path).json()
    assert [row["id"] for row in current["lines"]] == [row["id"] for row in order["lines"]]
    assert [row["remaining_quantity"] for row in current["lines"]] == ["200", "240"]
    assert current["lines"][0]["source_quantity_text"] == "360"
    assert current["amendments"][0]["content"]["actor_id"] == str(pg.actor.user_id)
    assert (
        pg.api.request("GET", f"/api/v1/documents/{order['revision_id']}/download").content
        == original
    )
    void = pg.api.command(
        f"/api/v1/deliveries/{delivery.json()['id']}/void",
        {"expected_version": 1, "reason": "Synthetic reversal"},
    )
    assert void.status_code == 200, void.text
    assert pg.api.request("GET", path).json()["lines"][0]["remaining_quantity"] == "400"


def test_due_buckets_sort_pagination_and_null_legacy(pg):
    body = order_body(pg)
    dates = [None, "2026-12-10", "2026-12-11", "2026-12-12", "2026-12-18", "2026-12-19"]
    body["lines"] = [
        {
            "description": "Synthetic part",
            "quantity": "1",
            "unit": "PCS",
            **({"due_date": due} if due else {}),
        }
        for due in dates
    ]
    saved = pg.api.command("/api/v1/orders", body)
    assert saved.status_code == 200, saved.text
    for bucket, expected in [
        ("overdue", [dates[1]]),
        ("today", [dates[2]]),
        ("next7", dates[3:5]),
        ("undated", [None]),
    ]:
        result = pg.api.request(
            "GET",
            "/api/v1/orders/open-lines",
            params={"due_filter": bucket, "as_of": "2026-12-11", "sort": "due_date"},
        )
        assert result.status_code == 200, result.text
        assert [row["due_date"] for row in result.json()["items"]] == expected
    tomorrow = pg.api.request("GET", "/api/v1/orders/open-lines", params={"due_on": "2026-12-12"})
    assert tomorrow.status_code == 200, tomorrow.text
    assert [row["due_date"] for row in tomorrow.json()["items"]] == ["2026-12-12"]
    cursor, actual = None, []
    while True:
        params = {"sort": "due_date", "as_of": "2026-12-11", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        result = pg.api.request("GET", "/api/v1/orders/open-lines", params=params).json()
        actual += [row["due_date"] for row in result["items"]]
        cursor = result["next_cursor"]
        if not cursor:
            break
        if not params.get("cursor"):
            mismatch = pg.api.request(
                "GET",
                "/api/v1/orders/open-lines",
                params={**params, "cursor": cursor, "due_filter": "today"},
            )
            assert mismatch.status_code == 422
    assert actual == dates[1:] + [None]


def test_amendment_confirm_permission_version_and_ownership_guards(pg):
    _, order = scheduled(pg)
    path = f"/api/v1/orders/{order['id']}/amendments"
    for overrides, code in [
        ({"human_confirmation": False}, "ORDER_AMENDMENT_CONFIRMATION_REQUIRED"),
        ({"expected_version": 99}, "VERSION_CONFLICT"),
        ({"source": " "}, "INVALID_INPUT"),
        ({"lines": [{"line_id": str(uuid4()), "due_date": None}]}, "DELIVERY_SOURCE_CONFLICT"),
    ]:
        result = pg.api.command(path, amendment(order, **overrides))
        assert result.json()["code"] == code, result.text
    from dataclasses import replace

    with pytest.raises(BusinessError) as forbidden:
        pg.runtime.orders.amend(
            replace(pg.actor, role="viewer"), uuid4(), UUID(order["id"]), amendment(order)
        )
    assert forbidden.value.code == "WRITE_FORBIDDEN"
    other = replace(
        pg.actor, organization_id=uuid4(), user_id=uuid4(), username="other-synthetic-admin"
    )
    with pg.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations(id,name) VALUES (:id,'Other Synthetic Factory')"),
            {"id": other.organization_id},
        )
        conn.execute(
            text(
                "INSERT INTO users(id,organization_id,username,password_hash,role) "
                "VALUES (:id,:org,:username,'unused','admin')"
            ),
            {"id": other.user_id, "org": other.organization_id, "username": other.username},
        )
    with pytest.raises(BusinessError) as hidden:
        pg.runtime.orders.amend(other, uuid4(), UUID(order["id"]), amendment(order))
    assert hidden.value.code == "ORDER_NOT_FOUND"
    assert pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()["version"] == 1
    assert pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()["amendments"] == []


def test_amendment_rollback_and_database_direct_mutation_guards(pg, monkeypatch):
    _, order = scheduled(pg)
    path = f"/api/v1/orders/{order['id']}"

    def fail(*args, **kwargs):
        raise BusinessError("SYNTHETIC_FAILURE", 409)

    with monkeypatch.context() as patch:
        patch.setattr(OrderRepository, "event", fail)
        assert pg.api.command(path + "/amendments", amendment(order)).status_code == 409
    current = pg.api.request("GET", path).json()
    assert current["lines"][0]["quantity"] == "360" and not current["amendments"]
    result = pg.api.command(path + "/amendments", amendment(order))
    assert result.status_code == 200, result.text
    for statement in [
        "UPDATE order_amendments SET content=content",
        "DELETE FROM order_amendments",
        "UPDATE order_lines SET quantity=quantity+1",
        "UPDATE order_lines SET due_date=NULL",
    ]:
        with pytest.raises(DBAPIError), pg.owner.begin() as conn:
            conn.execute(text(statement))


def test_short_closed_is_separate_and_protects_amend_revision_delete(pg):
    body, order = scheduled(pg)
    path = f"/api/v1/orders/{order['id']}"
    closed = pg.api.command(
        path + "/short-closures",
        {
            "expected_version": order["version"],
            "order_line_id": order["lines"][0]["id"],
            "reason": "Synthetic short delivery",
            "quantity": "100",
            "business_date": "2026-12-11",
        },
    )
    assert closed.status_code == 200, closed.text
    current = pg.api.request("GET", path).json()
    assert current["lines"][0]["remaining_quantity"] == "260"
    assert current["lines"][0]["delivered_quantity"] == "0"
    bad = amendment(current, lines=[{"line_id": order["lines"][0]["id"], "quantity": "99"}])
    assert (
        pg.api.command(path + "/amendments", bad).json()["code"]
        == "ORDER_AMENDMENT_BELOW_FULFILLED"
    )
    assert (
        pg.api.command(
            path + "/revisions",
            {"order": body, "expected_version": current["version"], "reason": "Synthetic revision"},
        ).json()["code"]
        == "ACTIVE_DELIVERY_BLOCKS_CHANGE"
    )
    assert (
        pg.api.command(
            path + "/delete", {"expected_version": current["version"], "reason": "Synthetic delete"}
        ).status_code
        == 409
    )


def test_concurrent_amend_and_delivery_serialize_on_order(pg):
    _, order = scheduled(pg)
    deliver = {
        "order_id": order["id"],
        "customer_id": pg.customer_id,
        "revision_id": order["revision_id"],
        "expected_version": 1,
        "delivery_date": "2026-12-11",
        "lines": [{"order_line_id": order["lines"][0]["id"], "quantity": "300"}],
    }

    def send(item):
        client = API(pg.app)
        client.cookies, client.csrf = pg.api.cookies, pg.api.csrf
        return client.command(*item)

    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                send,
                [
                    ("/api/v1/deliveries", deliver),
                    (
                        f"/api/v1/orders/{order['id']}/amendments",
                        amendment(
                            order, lines=[{"line_id": order["lines"][0]["id"], "quantity": "250"}]
                        ),
                    ),
                ],
            )
        )
    assert sorted(result.status_code for result in results) == [200, 409]
    current = pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()
    assert current["version"] == 2
    assert current["lines"][0]["remaining_quantity"] in {"60", "250"}


@pytest.mark.parametrize("due", ["2026-02-30", "tomorrow", "20261211", "", "2026-1-01", 123])
def test_invalid_due_dates_rejected(due):
    from test_order_contract import payload

    body = payload()
    body["lines"][0]["due_date"] = due
    with pytest.raises(BusinessError):
        prepare_order(body)


def test_due_date_stock_comparison_with_real_inventory_and_orders(pg, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "apps/mcp/src"))
    from factoryflow_mcp.delivery_stock import delivery_stock
    from test_postgres_inventory import make_order, opening
    from test_postgres_materials import create_material

    material = create_material(pg)
    first = make_order(pg, [material], quantity="360")
    second = make_order(pg, [material], quantity="240")
    for order in (first, second):
        result = pg.api.command(
            f"/api/v1/orders/{order['id']}/amendments",
            amendment(
                order, lines=[{"line_id": order["lines"][0]["id"], "due_date": "2026-12-12"}]
            ),
        )
        assert result.status_code == 200, result.text
    opening(pg, material, "500")

    class LiveReads:
        def open_orders(self, **kwargs):
            response = pg.api.request(
                "GET",
                "/api/v1/orders/open-lines",
                params={key: value for key, value in kwargs.items() if value is not None},
            )
            assert response.status_code == 200, response.text
            return response.json()

        def inventory(self, material_id):
            response = pg.api.request("GET", f"/api/v1/inventory/{material_id}")
            assert response.status_code == 200, response.text
            return {"items": [response.json()]}

    result = delivery_stock(LiveReads(), "2026-12-12")
    assert len(result["items"]) == 1
    assert result["items"][0]["required_quantity"] == "600"
    assert result["items"][0]["shortage"] == "100"
    assert len(result["items"][0]["lines"]) == 2


@pytest.mark.parametrize("second_quantity", [None, "260"])
def test_proposal_link_prefills_and_human_confirmation_uses_original_version(
    pg, monkeypatch, second_quantity
):
    monkeypatch.syspath_prepend(str(ROOT / "apps/mcp/src"))
    from urllib.parse import unquote, urlsplit

    from factoryflow_mcp.order_date_proposal import LineChange, propose_changes

    _, order = scheduled(pg)
    edits = [LineChange(line_id=order["lines"][0]["id"], due_date="2026-12-21")]
    if second_quantity is not None:
        edits.append(LineChange(line_id=order["lines"][1]["id"], quantity=second_quantity))
    proposal = propose_changes(order, edits, "http://127.0.0.1:18123")
    assert proposal["status"] == "proposal_only"
    pending = json.loads(
        unquote(urlsplit(proposal["review_url"]).fragment.removeprefix("order-amendment="))
    )
    path = f"/api/v1/orders/{order['id']}"
    assert pg.api.request("GET", path).json()["version"] == 1
    body = amendment(
        order,
        expected_version=pending["expected_version"],
        lines=[
            {field: row[field] for field in ("line_id", "due_date", "quantity")}
            for row in pending["lines"]
        ],
    )
    body["human_confirmation"] = False
    assert pg.api.command(path + "/amendments", body).status_code == 422
    body["human_confirmation"] = True
    result = pg.api.command(path + "/amendments", body)
    assert result.status_code == 200, result.text
    current = pg.api.request("GET", path).json()
    assert current["lines"][0]["due_date"] == "2026-12-21"
    assert current["lines"][1]["due_date"] == "2026-12-22"
    assert current["lines"][0]["quantity"] == "360"
    assert current["lines"][1]["quantity"] == (second_quantity or "240")
    assert pg.api.command(path + "/amendments", body).json()["code"] == "VERSION_CONFLICT"


@pytest.mark.parametrize("gap", ["order_version", "event", "one_line"])
def test_partial_amendment_cannot_commit_even_if_application_forgets_a_write(pg, monkeypatch, gap):
    _, order = scheduled(pg)
    expected = deepcopy(order["lines"])
    if gap == "event":
        monkeypatch.setattr(OrderRepository, "event", lambda *args: None)
    elif gap == "order_version":
        monkeypatch.setattr(OrderRepository, "advance_version", lambda *args: None)
    else:
        # The isolated fixture suppresses one update after the real evidence was inserted.
        with pg.owner.begin() as conn:
            conn.execute(
                text("""
              CREATE FUNCTION skip_second_amended_line() RETURNS trigger LANGUAGE plpgsql AS $$
              BEGIN IF OLD.line_number=2 THEN RETURN NULL; END IF; RETURN NEW; END $$;
              CREATE TRIGGER skip_second_amended_line BEFORE UPDATE OF quantity ON order_lines
                FOR EACH ROW EXECUTE FUNCTION skip_second_amended_line()
            """)
            )
    body = amendment(order, lines=[{"line_id": line["id"], "quantity": "400"} for line in expected])
    with pytest.raises(BusinessError, match="INTEGRITY_CONFLICT"):
        pg.runtime.orders.amend(pg.actor, uuid4(), UUID(order["id"]), body)
    current = pg.api.request("GET", f"/api/v1/orders/{order['id']}").json()
    assert current["version"] == 1 and current["lines"] == expected and not current["amendments"]


def test_confirm_with_material_and_physical_return_lock_catalog_before_customer(pg, monkeypatch):
    from threading import Event

    from factoryflow.modules.inventory.application.delivery import InventoryDeliveryEffects
    from factoryflow.modules.materials.application.service import MaterialCatalog
    from test_postgres_delivery_exceptions import change, sample
    from test_postgres_inventory import make_order, ok, stock

    material, order, delivery = sample(pg)
    entering_catalog, return_has_catalog = Event(), Event()
    lock_catalog = MaterialCatalog.lock
    lock_stock = InventoryDeliveryEffects.lock

    def before_confirm(self, actor):
        if not entering_catalog.is_set():
            entering_catalog.set()
            assert return_has_catalog.wait(10)
        return lock_catalog(self, actor)

    def on_return(self, actor):
        lock_stock(self, actor)
        return_has_catalog.set()

    monkeypatch.setattr(MaterialCatalog, "lock", before_confirm)
    monkeypatch.setattr(InventoryDeliveryEffects, "lock", on_return)
    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(make_order, pg, [material])
        assert entering_catalog.wait(10)
        client = API(pg.app)
        client.cookies, client.csrf = pg.api.cookies, pg.api.csrf
        ok(
            client.command(
                f"/api/v1/deliveries/{delivery['id']}/returns", change(order, restock=True)
            )
        )
        assert future.result(timeout=15)["lines"][0]["material_id"] == material["id"]
    assert stock(pg, material)["account"]["balance"] == "6"
