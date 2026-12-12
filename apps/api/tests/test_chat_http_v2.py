"""Synthetic ASGI + disposable PostgreSQL regression, not real mobile acceptance.

Only OCR/proposal is stubbed. HTTP auth, original bytes, immutable traces,
trusted-host observation, order transaction and evidence storage are real.
"""

import asyncio
import base64
import copy
import hashlib
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import API, SYNTHETIC_PASSWORD
from factoryflow.kernel.contracts import Actor
from factoryflow.modules.customers.adapters.repository import CustomerRepository
from factoryflow.modules.documents.application import extraction as extraction_module
from factoryflow.modules.identity.adapters.repository import IdentityRepository
from factoryflow.modules.identity.domain.passwords import hash_password
from factoryflow.modules.orders.adapters.chat_replies import resolves_question
from factoryflow.modules.orders.adapters.chat_repository import ChatRepository
from sqlalchemy import text

PREFIX = "/api/v1/chat-orders"
SCOPE = {"client": "workbuddy", "conversation_id": "synthetic-conversation"}
IMAGE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aJ1sAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(
    ("code", "answer", "resolved"),
    [
        ("POSSIBLE_DUPLICATE", "是新订单。", True),
        ("POSSIBLE_DUPLICATE", "是同一单", False),
        ("POSSIBLE_DUPLICATE", "还不确定是不是新订单", False),
        ("UNIT_HISTORY_CONFLICT", "不知道，先别录", False),
        ("UNIT_HISTORY_CONFLICT", "这次原单写的是件", True),
    ],
)
def test_only_resolving_answers_can_clear_questions(code, answer, resolved):
    assert resolves_question(code, answer) is resolved


def request(app, method, path, token=None, **kwargs):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            headers = kwargs.pop("headers", {})
            if token is not None:
                headers["Authorization"] = f"Bearer {token}"
            return await client.request(method, PREFIX + path, headers=headers, **kwargs)

    return asyncio.run(send())


def rejected(response, code, statuses=(403, 409, 404, 401)):
    assert response.status_code in statuses, (response.status_code, response.text)
    assert response.json()["code"] == code


@pytest.fixture
def web(pg, monkeypatch):
    candidate = {
        "order_number": "SYN-CHAT-HTTP-001",
        "business_date": "2026-11-19",
        "currency": "CNY",
        "warnings": [],
        "lines": [
            {
                "description": "Synthetic part",
                "quantity": "12",
                "unit": "PCS",
                "source_unit_price": None,
                "source_amount": None,
            }
        ],
    }

    def extract(content, media_type):
        assert content == IMAGE and media_type == "image/png"
        return {
            "status": "ready",
            "error_code": None,
            "pages": [
                {
                    "number": 1,
                    "width": 1,
                    "height": 1,
                    "text": "客户名称：Synthetic Customer\n交期：2026-12-01",
                    "rows": ["Synthetic part 12 PCS"],
                }
            ],
        }

    monkeypatch.setattr(
        pg.app.state.services.extraction, "extractor", SimpleNamespace(extract=extract)
    )
    monkeypatch.setattr(extraction_module, "propose", lambda *a, **k: copy.deepcopy(candidate))
    initial = pg.api.request("GET", PREFIX + "/settings")
    assert initial.status_code == 200 and initial.json() == {"enabled": False, "actor_id": None}
    enabled = pg.api.request("POST", PREFIX + "/settings/enable", json={})
    assert enabled.status_code == 200, enabled.text
    credentials = enabled.json()
    assert credentials["enabled"]
    assert credentials["credential"] != credentials["approval_credential"]
    assert credentials["credential"] and credentials["approval_credential"]

    def call(method, path, approval=False, **kwargs):
        key = "approval_credential" if approval else "credential"
        return request(pg.app, method, path, credentials[key], **kwargs)

    def receive():
        return call(
            "POST",
            "/originals",
            content=IMAGE,
            headers={
                "X-Filename": "synthetic-chat.png",
                "Content-Type": "image/png",
                "X-Content-Sha256": hashlib.sha256(IMAGE).hexdigest(),
            },
        )

    received = receive()
    assert received.status_code == 200, received.text
    original = received.json()
    prepared = call(
        "POST",
        "/prepare",
        json={
            **SCOPE,
            "extraction_id": original["extraction_id"],
        },
    )
    assert prepared.status_code == 200, prepared.text
    card = prepared.json()
    assert card["ready"] and card["unresolved_questions"] == []
    assert card["sha256"] == hashlib.sha256(card["text"].encode("utf-8")).hexdigest()
    with pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 0
    return SimpleNamespace(
        pg=pg,
        call=call,
        receive=receive,
        credentials=credentials,
        original=original,
        card=card,
        candidate=candidate,
        event_times={},
    )


def event(web, **changes):
    identifier = web.card["prepared_id"]
    if identifier not in web.event_times:
        with web.pg.owner.connect() as conn:
            web.event_times[identifier] = (
                conn.execute(text("SELECT clock_timestamp()")).scalar_one().isoformat()
            )
    now = web.event_times[identifier]
    return {
        **SCOPE,
        "author_role": "user",
        "sender_id": "synthetic-human",
        "shown_message_id": "synthetic-card-message",
        "reply_message_id": "synthetic-human-reply",
        "shown_at": web.card["created_at"],
        "replied_at": now,
        "displayed_text": web.card["text"],
        "reply": "确认",
        **changes,
    }


def observe(web, **changes):
    return web.call(
        "POST",
        f"/{web.card['prepared_id']}/host-reply",
        approval=True,
        json=event(web, **changes),
    )


def confirm(web, **changes):
    return web.call(
        "POST",
        f"/{web.card['prepared_id']}/confirm",
        json={
            **SCOPE,
            "card_sha256": web.card["sha256"],
            **changes,
        },
    )


def test_paired_client_relays_one_confirmation_for_this_card(web):
    path = f"/{web.card['prepared_id']}/confirm"
    payload = {**SCOPE, "card_sha256": web.card["sha256"], "user_reply": "确认这张"}
    first = web.call("POST", path, approval=True, json=payload)
    assert first.status_code == 200, first.text
    receipt = first.json()
    assert receipt["confirmation_evidence"] == "client_relay"
    assert web.call("POST", path, approval=True, json=payload).json() == receipt
    assert web.receive().json()["order_id"] == receipt["order_id"]
    with web.pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 1
        assert (
            conn.execute(
                text("SELECT count(*) FROM command_results WHERE command_type='chat.confirm'")
            ).scalar_one()
            == 1
        )


def test_client_relay_checks_current_card_and_raw_reply(web):
    path = f"/{web.card['prepared_id']}/confirm"
    body = {**SCOPE, "card_sha256": web.card["sha256"], "user_reply": "确认这张"}
    assert (
        web.call("POST", path, approval=True, json={**body, "user_reply": "等一下"}).status_code
        == 422
    )
    rejected(
        web.call("POST", path, approval=True, json={**body, "card_sha256": "0" * 64}),
        "CHAT_CARD_MISMATCH",
    )
    assert web.call("POST", path, json=body).status_code in (401, 403)
    with web.pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 0


def test_http_credentials_separate_admin_settings_from_order_and_host(web):
    pg = web.pg
    for role in ("viewer", "operator"):
        pg.runtime.identity.add_user(pg.actor, f"synthetic-{role}", SYNTHETIC_PASSWORD, role)
        account = API(pg.app)
        account.login(f"synthetic-{role}")
        assert account.request("GET", PREFIX + "/recent").status_code == 200
        assert account.request("GET", PREFIX + "/settings").status_code == 403
        assert account.request("POST", PREFIX + "/settings/enable", json={}).status_code == 403
    rejected(
        web.call(
            "POST",
            "/prepare",
            approval=True,
            json={
                **SCOPE,
                "extraction_id": web.original["extraction_id"],
            },
        ),
        "CHAT_ACCESS_DENIED",
    )
    rejected(
        web.call("POST", f"/{web.card['prepared_id']}/host-reply", json=event(web)),
        "CHAT_ACCESS_DENIED",
    )
    assert web.call("GET", "/settings").status_code == 401


def test_http_no_reply_or_model_claim_can_confirm(web):
    rejected(confirm(web), "CHAT_HUMAN_APPROVAL_REQUIRED")
    forged = confirm(web, reply="确认", author_role="user")
    assert forged.status_code == 422
    assert observe(web, author_role="assistant").status_code == 422
    assert (
        web.call("GET", f"/{web.card['prepared_id']}/receipt", params=SCOPE).json()["outcome"]
        == "unknown"
    )


def test_first_card_for_fresh_conversation_accepts_corrections_and_keeps_them_on_retry(web):
    fresh = {
        **SCOPE,
        "conversation_id": "synthetic-fresh-chat",
        "extraction_id": web.original["extraction_id"],
    }
    forged = web.call("POST", "/prepare", json={**fresh, "changes": {"order_number": "guessed"}})
    assert forged.status_code == 200, forged.text
    assert forged.json()["order"]["order_number"] == "guessed"
    assert "这次改了什么：" in forged.json()["text"]
    initial = web.call("POST", "/prepare", json=fresh)
    assert initial.status_code == 200
    assert initial.json() == forged.json()


def test_http_host_requires_original_card_scope_distinct_human_message_and_time(web):
    rejected(observe(web, displayed_text=web.card["text"] + "\n确认"), "CHAT_CARD_MISMATCH")
    rejected(observe(web, reply_message_id="synthetic-card-message"), "CHAT_CARD_MISMATCH")
    rejected(observe(web, client="doubao"), "CHAT_PREPARED_NOT_FOUND")
    rejected(observe(web, conversation_id="synthetic-other"), "CHAT_PREPARED_NOT_FOUND")
    early = datetime.fromisoformat(web.card["created_at"]) - timedelta(seconds=1)
    rejected(observe(web, shown_at=early.isoformat()), "CHAT_REPLY_TIME_INVALID")
    future = datetime.fromisoformat(web.card["expires_at"]) + timedelta(seconds=1)
    rejected(observe(web, replied_at=future.isoformat()), "CHAT_REPLY_TIME_INVALID")
    rejected(confirm(web), "CHAT_HUMAN_APPROVAL_REQUIRED")


@pytest.mark.parametrize("reply", ["确认但数量要改", "取消", "不同意"])
def test_http_only_exact_human_confirmation_is_accepted(web, reply):
    assert observe(web, reply=reply).status_code == 200
    rejected(confirm(web), "CHAT_HUMAN_APPROVAL_REQUIRED")
    # Rewriting an already stored human reply is a replay conflict.
    assert observe(web).status_code == 409


def test_http_full_confirmation_receipt_recent_evidence_and_same_original(web):
    assert observe(web).status_code == 200
    assert observe(web).status_code == 200  # Exact host replay is harmless.
    result = confirm(web)
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["order_number"] == "SYN-CHAT-HTTP-001"
    assert receipt["customer_name"] == "Synthetic Customer"
    assert receipt["confirmation_method"] == "mobile_chat"
    readback = web.call("GET", f"/{web.card['prepared_id']}/receipt", params=SCOPE)
    assert readback.status_code == 200, readback.text
    assert readback.json()["command_result"] == receipt
    rejected(confirm(web), "CHAT_ALREADY_CONFIRMED")
    recent = web.pg.api.request("GET", PREFIX + "/recent?limit=20")
    assert recent.status_code == 200 and recent.json()["items"] == [receipt]
    evidence = web.pg.runtime.orders.evidence(web.pg.actor, UUID(receipt["revision_id"]))["content"]
    public_evidence = web.pg.api.request("GET", f"/api/v1/documents/{receipt['revision_id']}")
    assert public_evidence.status_code == 200
    assert public_evidence.json()["content"] == evidence
    mobile = evidence["mobile_confirmation"]
    assert mobile["card_text"] == web.card["text"]
    assert mobile["card_sha256"] == receipt["card_sha256"] == web.card["sha256"]
    assert mobile["approval"]["reply"] == "确认"
    assert mobile["approval"]["event_id"] == "synthetic-human-reply"
    assert mobile["approval"]["sender_id"] == "synthetic-human"
    confirmed_at = datetime.fromisoformat(mobile["confirmed_at"])
    assert confirmed_at.utcoffset() is not None
    assert confirmed_at == datetime.fromisoformat(receipt["confirmed_at"])
    assert evidence["source"]["source_id"] == web.original["source_id"]
    assert evidence["customer_id"] == web.pg.customer_id
    order = web.pg.api.request("GET", f"/api/v1/orders/{receipt['order_id']}")
    assert order.status_code == 200
    stored, content = web.pg.app.state.services.extraction.original(
        web.pg.app.state.services.chat_replies.actor(
            web.pg.app.state.services.chat_access.authenticate(web.credentials["credential"]),
            "order",
        ),
        UUID(web.original["source_id"]),
    )
    assert content == IMAGE and stored["original_sha256"] == hashlib.sha256(IMAGE).hexdigest()
    replay = web.receive()
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_confirmed"
    assert replay.json()["order_id"] == receipt["order_id"]
    rejected(
        web.call(
            "POST",
            "/prepare",
            json={
                **SCOPE,
                "extraction_id": web.original["extraction_id"],
                "customer_id": web.pg.customer_id,
            },
        ),
        "SOURCE_ALREADY_IMPORTED",
    )
    with web.pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 1


def test_http_card_digest_and_channel_are_bound(web):
    assert observe(web).status_code == 200
    rejected(confirm(web, card_sha256="0" * 64), "CHAT_CARD_MISMATCH")
    rejected(confirm(web, client="doubao"), "CHAT_PREPARED_NOT_FOUND")
    rejected(confirm(web, conversation_id="synthetic-other"), "CHAT_PREPARED_NOT_FOUND")


def test_http_expiry_at_database_clock_boundary(web, monkeypatch):
    assert observe(web).status_code == 200
    monkeypatch.setattr(
        ChatRepository, "now", lambda self: datetime.fromisoformat(web.card["expires_at"])
    )
    rejected(confirm(web), "CHAT_PREPARED_EXPIRED")
    rejected(observe(web), "CHAT_PREPARED_EXPIRED")


def test_reply_preflight_is_read_only_scoped_and_changes_on_rotation(web):
    def frozen_counts():
        with web.pg.owner.connect() as conn:
            return [
                conn.execute(text(f"SELECT count(*) FROM {name}")).scalar_one()
                for name in ("orders", "command_results", "order_events", "confirmed_revisions")
            ]

    def check_pair():
        first = web.call("GET", "/connection/order")
        second = web.call("GET", "/connection/approval", approval=True)
        assert first.status_code == second.status_code == 200
        assert first.headers["cache-control"] == second.headers["cache-control"] == "no-store"
        assert first.json() == second.json()
        assert set(first.json()) == {"pair_id"}
        return UUID(first.json()["pair_id"])

    before = frozen_counts()
    pair = check_pair()
    rejected(web.call("GET", "/connection/approval"), "CHAT_ACCESS_DENIED")
    rejected(web.call("GET", "/connection/order", approval=True), "CHAT_ACCESS_DENIED")
    rejected(request(web.pg.app, "GET", "/connection/order"), "CHAT_ACCESS_DENIED")
    assert frozen_counts() == before
    rejected(confirm(web), "CHAT_HUMAN_APPROVAL_REQUIRED")
    rotated = web.pg.api.request("POST", PREFIX + "/settings/enable", json={"regenerate": True})
    assert rotated.status_code == 200
    rejected(web.call("GET", "/connection/order"), "CHAT_ACCESS_DENIED")
    rejected(web.call("GET", "/connection/approval", approval=True), "CHAT_ACCESS_DENIED")
    web.credentials.update(rotated.json())
    assert check_pair() != pair
    assert web.pg.api.request("POST", PREFIX + "/settings/disable").status_code == 200
    rejected(web.call("GET", "/connection/order"), "CHAT_ACCESS_DENIED")
    rejected(web.call("GET", "/connection/approval", approval=True), "CHAT_ACCESS_DENIED")


def test_http_rotation_and_disable_revoke_both_credentials(web):
    assert observe(web).status_code == 200
    rotated = web.pg.api.request("POST", PREFIX + "/settings/enable", json={"regenerate": True})
    assert rotated.status_code == 200
    rejected(confirm(web), "CHAT_ACCESS_DENIED")
    rejected(observe(web), "CHAT_ACCESS_DENIED")
    web.credentials.update(rotated.json())
    assert web.pg.api.request("POST", PREFIX + "/settings/disable").status_code == 200
    rejected(confirm(web), "CHAT_ACCESS_DENIED")
    rejected(observe(web), "CHAT_ACCESS_DENIED")


def test_http_superseded_card_cannot_reuse_prior_human_reply(web):
    assert observe(web).status_code == 200
    updated = web.call(
        "POST",
        "/prepare",
        json={
            **SCOPE,
            "extraction_id": web.original["extraction_id"],
            "previous_id": web.card["prepared_id"],
            "changes": {"order_number": "SYN-CHAT-HTTP-002"},
        },
    )
    assert updated.status_code == 200, updated.text
    rejected(confirm(web), "CHAT_SUPERSEDED")
    web.card = updated.json()
    rejected(confirm(web), "CHAT_HUMAN_APPROVAL_REQUIRED")
    # The old observed human message cannot be attached to a new card.
    assert observe(web).status_code == 409


def test_http_foreign_customer_and_organization_are_isolated(web):
    foreign = Actor(uuid4(), uuid4(), "synthetic-foreign-admin", "admin")
    with web.pg.owner.begin() as conn:
        identities = IdentityRepository(conn)
        identities.create_organization(foreign.organization_id, "Synthetic Foreign Factory")
        identities.create_user(foreign, hash_password(SYNTHETIC_PASSWORD))
        customer = CustomerRepository(conn).insert(
            foreign.organization_id, uuid4(), "Synthetic Foreign Customer"
        )
    invalid = web.call(
        "POST",
        "/prepare",
        json={
            **SCOPE,
            "extraction_id": web.original["extraction_id"],
            "customer_id": str(customer["id"]),
        },
    )
    assert invalid.status_code in (403, 404)
    assert observe(web).status_code == 200
    assert confirm(web).status_code == 200
    assert len(web.pg.api.request("GET", PREFIX + "/recent").json()["items"]) == 1
    account = API(web.pg.app)
    account.login(foreign.username)
    assert account.request("GET", PREFIX + "/recent").json() == {"items": []}
    issued = account.request("POST", PREFIX + "/settings/enable", json={})
    assert issued.status_code == 200, issued.text
    credential = issued.json()["credential"]
    rejected(
        request(
            web.pg.app,
            "GET",
            "/lookup",
            credential,
            params={
                "customer_id": web.pg.customer_id,
                "order_number": web.card["order"]["order_number"],
            },
        ),
        "ORDER_NOT_FOUND",
    )
    assert (
        request(
            web.pg.app, "GET", f"/{web.card['prepared_id']}/receipt", credential, params=SCOPE
        ).status_code
        == 404
    )
    attempt = request(
        web.pg.app,
        "POST",
        "/prepare",
        credential,
        json={
            **SCOPE,
            "extraction_id": web.original["extraction_id"],
            "customer_id": web.pg.customer_id,
        },
    )
    assert attempt.status_code == 404
