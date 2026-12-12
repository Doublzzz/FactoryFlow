"""Synthetic mobile-cycle regression against disposable PostgreSQL; OCR is stubbed."""

import asyncio
import copy
import hashlib
from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from factoryflow.modules.orders.adapters.chat_repository import ChatRepository
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy import text
from test_chat_http_v2 import IMAGE, SCOPE, observe, rejected, request
from test_chat_http_v2 import web as web  # noqa: F401 - shared real HTTP/PG fixture


@pytest.fixture
def mobile(web, monkeypatch):
    lines = [
        {
            "item_code": code,
            "item_name": name,
            "description": f"{code} {name}",
            "quantity": quantity,
            "unit": "PCS",
            "source_unit_price": price,
            "source_amount": amount,
        }
        for code, name, quantity, price, amount in (
            ("MOB-A", "合成件甲", "12", "2.50", "30.00"),
            ("MOB-B", "合成件乙", "7", "4.00", "28.00"),
        )
    ]
    web.candidate.update(
        order_number="SYN-MOBILE-CYCLE",
        customer_name="Synthetic Customer",
        due_date="2026-12-01",
        lines=lines,
    )

    def extract(content, media_type):
        assert content.startswith(b"\x89PNG\r\n\x1a\n") and media_type == "image/png"
        return {
            "status": "ready",
            "error_code": None,
            "pages": [
                {
                    "number": 1,
                    "width": 1,
                    "height": 1,
                    "text": "客户名称：Synthetic Customer"
                    + (
                        "\n交期：" + web.candidate["due_date"]
                        if web.candidate.get("due_date")
                        else ""
                    ),
                    "rows": [line["description"] for line in lines],
                }
            ],
        }

    monkeypatch.setattr(
        web.pg.app.state.services.extraction, "extractor", SimpleNamespace(extract=extract)
    )
    web.reading = {
        key: copy.deepcopy(value) for key, value in web.candidate.items() if key != "warnings"
    }
    web.reading.update(
        printed_total_quantity="19",
        printed_total_amount="58.00",
        printed_line_count=2,
        printed_rows=[
            {
                "ordinal": index,
                "item_code": line["item_code"],
                "quantity": line["quantity"],
                "source_amount": line["source_amount"],
            }
            for index, line in enumerate(lines, 1)
        ],
    )

    def receive(suffix=b"mobile-cycle", *, content=None):
        content = IMAGE + suffix if content is None else content
        response = web.call(
            "POST",
            "/originals",
            content=content,
            headers={
                "X-Filename": "synthetic-mobile.png",
                "Content-Type": "image/png",
                "X-Content-Sha256": hashlib.sha256(content).hexdigest(),
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    web.receive_mobile = receive
    web.original = receive()
    return web


def prepare(mobile, **changes):
    response = mobile.call(
        "POST",
        "/prepare",
        json={
            **SCOPE,
            "extraction_id": mobile.original["extraction_id"],
            **changes,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def relay(mobile, card):
    return mobile.call(
        "POST",
        f"/{card['prepared_id']}/confirm",
        approval=True,
        json={
            **SCOPE,
            "card_sha256": card["sha256"],
            "user_reply": "确认这张",
        },
    )


def counts(mobile):
    with mobile.pg.owner.connect() as conn:
        return tuple(
            conn.execute(text(query)).scalar_one()
            for query in (
                "SELECT count(*) FROM orders",
                "SELECT count(*) FROM command_results WHERE command_type='chat.confirm'",
            )
        )


def test_first_message_multi_edits_followup_expiry_and_raw_evidence(mobile, monkeypatch):
    first = prepare(
        mobile,
        customer_id=mobile.pg.customer_id,
        agent_reading=mobile.reading,
        row_edits=[
            {"line_number": 1, "item_name": "合成件甲核样"},
            {"line_number": 2, "specification": "SYN-B"},
        ],
    )
    assert first["ready"] and first["unresolved_questions"] == []
    assert first["dual_read"]["agent_reading"] == mobile.reading
    assert "第 1 行名称" in first["text"] and "第 2 行规格" in first["text"]
    assert counts(mobile) == (0, 0)
    second = prepare(
        mobile,
        previous_id=first["prepared_id"],
        row_edits=[
            {"line_number": 1, "specification": "SYN-A"},
            {"line_number": 2, "item_name": "合成件乙核样"},
        ],
    )
    assert second["ready"]
    assert second["order"]["lines"][0]["item_name"] == "合成件甲核样"
    assert second["order"]["lines"][1]["specification"] == "SYN-B"
    assert second["dual_read"] == first["dual_read"]
    rejected(relay(mobile, first), "CHAT_SUPERSEDED")
    assert prepare(mobile) == second
    real_now = ChatRepository.now
    future = datetime.fromisoformat(second["expires_at"]) + timedelta(seconds=1)
    with monkeypatch.context() as patch:
        patch.setattr(ChatRepository, "now", lambda self: future)
        rejected(relay(mobile, second), "CHAT_PREPARED_EXPIRED")
        fresh = prepare(mobile)
        assert fresh["prepared_id"] != second["prepared_id"] and fresh["ready"]
        assert fresh["order"] == second["order"] and fresh["dual_read"] == first["dual_read"]
        assert prepare(mobile) == fresh
        result = relay(mobile, fresh)
        assert result.status_code == 200, result.text
        assert relay(mobile, fresh).json() == result.json()
    assert ChatRepository.now is real_now
    assert counts(mobile) == (1, 1)
    receipt = result.json()
    saved = mobile.pg.runtime.orders.evidence(mobile.pg.actor, UUID(receipt["revision_id"]))[
        "content"
    ]
    assert saved["mobile_confirmation"]["dual_read"] == first["dual_read"]
    assert saved["mobile_confirmation"]["approval"]["reply"] == "确认这张"
    assert saved["mobile_confirmation"]["card_text"] == fresh["text"]
    assert [line["source_amount"] for line in saved["order"]["lines"]] == ["30.00", "28.00"]
    assert mobile.receive_mobile()["order_id"] == receipt["order_id"]


def test_exact_lookup_cross_conversation_reencoded_source_and_new_order(mobile):
    first = prepare(mobile, agent_reading=mobile.reading)
    result = relay(mobile, first)
    assert result.status_code == 200, result.text
    receipt = result.json()
    snapshot = counts(mobile)
    lookup = mobile.call(
        "GET",
        "/lookup",
        params={
            "customer_id": mobile.pg.customer_id,
            "order_number": "SYN-MOBILE-CYCLE",
        },
    )
    assert lookup.status_code == 200, lookup.text
    original = lookup.json()
    assert original["id"] == receipt["order_id"] and len(original["lines"]) == 2
    assert original["lines"][0]["source_amount"] == "30.00"
    assert counts(mobile) == snapshot
    # Re-encode the same pixels with different PNG metadata/compression. Identity
    # lookup still finds the original; neither path merges or replaces an order.
    encoded = BytesIO()
    metadata = PngInfo()
    metadata.add_text("synthetic", "re-encoded mobile attachment")
    with Image.open(BytesIO(IMAGE)) as image:
        image.save(encoded, format="PNG", pnginfo=metadata, compress_level=1)
        with Image.open(BytesIO(encoded.getvalue())) as decoded:
            assert decoded.tobytes() == image.tobytes()
    assert encoded.getvalue() != IMAGE + b"mobile-cycle"
    mobile.original = mobile.receive_mobile(content=encoded.getvalue())
    assert mobile.original["source_id"] != first["source_id"]
    assert mobile.original["status"] == "pending_confirmation"
    candidate = prepare(mobile, agent_reading=mobile.reading, conversation_id="synthetic-new-chat")
    assert "POSSIBLE_DUPLICATE" in {q["code"] for q in candidate["unresolved_questions"]}
    assert counts(mobile) == snapshot
    # A user-authorized distinct order number still needs duplicate review and
    # a fresh card confirmation, even when all line quantities are identical.
    fresh = prepare(
        mobile,
        agent_reading=None,
        conversation_id="synthetic-new-chat",
        previous_id=candidate["prepared_id"],
        changes={"order_number": "SYN-MOBILE-NEW"},
    )
    assert not fresh["ready"]
    mobile.card = fresh
    assert (
        observe(mobile, conversation_id="synthetic-new-chat", reply="是新订单").status_code == 200
    )
    approved = prepare(
        mobile,
        conversation_id="synthetic-new-chat",
        previous_id=fresh["prepared_id"],
        answers=[
            {
                "code": "POSSIBLE_DUPLICATE",
                "field": "order_number",
                "answer": "是新订单",
            }
        ],
    )
    assert approved["ready"]
    confirmed = mobile.call(
        "POST",
        f"/{approved['prepared_id']}/confirm",
        approval=True,
        json={
            **SCOPE,
            "conversation_id": "synthetic-new-chat",
            "card_sha256": approved["sha256"],
            "user_reply": "确认这张",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["order_id"] != receipt["order_id"] and counts(mobile) == (2, 2)
    assert (
        mobile.call(
            "GET",
            "/lookup",
            params={
                "customer_id": mobile.pg.customer_id,
                "order_number": "SYN-MOBILE-CYCLE",
            },
        ).json()
        == original
    )
    rejected(
        mobile.call(
            "GET",
            "/lookup",
            params={
                "customer_id": str(uuid4()),
                "order_number": "SYN-MOBILE-CYCLE",
            },
        ),
        "ORDER_NOT_FOUND",
    )
    rejected(
        mobile.call(
            "GET",
            "/lookup",
            approval=True,
            params={
                "customer_id": mobile.pg.customer_id,
                "order_number": "SYN-MOBILE-CYCLE",
            },
        ),
        "CHAT_ACCESS_DENIED",
    )


def test_mcp_real_protocol_http_pg_lost_confirmation_reply(mobile, tmp_path):
    # Optional connector dependency is loaded only for this integrated check.
    mcp = pytest.importorskip("mcp")
    from factoryflow_mcp.chat_orders import ChatConfig, create_chat_server

    lost = []

    def bridge(req):
        response = request(
            mobile.pg.app,
            req.method,
            req.url.path.removeprefix("/api/v1/chat-orders"),
            headers=dict(req.headers),
            content=req.content,
            params=dict(req.url.params),
        )
        if req.url.path.endswith("/confirm") and response.status_code == 200 and not lost:
            lost.append(True)
            raise httpx.ReadError("synthetic lost response after PostgreSQL commit", request=req)
        return httpx.Response(response.status_code, json=response.json())

    config = ChatConfig(
        "http://127.0.0.1:18123",
        mobile.credentials["credential"],
        SCOPE["client"],
        SCOPE["conversation_id"],
        str(tmp_path),
    )
    server = create_chat_server(
        config,
        transport=httpx.MockTransport(bridge),
        relay_credential=mobile.credentials["approval_credential"],
    )

    async def run():
        async with mcp.Client(server) as client:
            card_result = await client.call_tool(
                "factoryflow_chat_prepare_order",
                {
                    "extraction_id": mobile.original["extraction_id"],
                    "customer_id": mobile.pg.customer_id,
                    "agent_reading": mobile.reading,
                    "row_edits": [
                        {"line_number": 1, "item_name": "合成件甲手机核样"},
                        {"line_number": 2, "item_name": "合成件乙手机核样"},
                    ],
                },
            )
            assert not card_result.is_error, card_result
            card = card_result.structured_content
            assert card["ready"]
            payload = {
                "prepared_id": card["prepared_id"],
                "displayed_text": card["text"],
                "user_reply": "确认这张",
            }
            unknown = await client.call_tool("factoryflow_chat_confirm_order", payload)
            assert unknown.is_error and "CONFIRMATION_OUTCOME_UNKNOWN" in str(unknown.content)
            check = await client.call_tool(
                "factoryflow_chat_check_order",
                {
                    "prepared_id": card["prepared_id"],
                },
            )
            assert check.structured_content["outcome"] == "confirmed"
            receipt = check.structured_content["command_result"]
            retry = await client.call_tool("factoryflow_chat_confirm_order", payload)
            assert not retry.is_error and retry.structured_content == receipt
            old = await client.call_tool(
                "factoryflow_chat_lookup_order",
                {
                    "customer_id": mobile.pg.customer_id,
                    "order_number": "SYN-MOBILE-CYCLE",
                },
            )
            assert old.structured_content["id"] == receipt["order_id"]

    asyncio.run(run())
    assert counts(mobile) == (1, 1)
