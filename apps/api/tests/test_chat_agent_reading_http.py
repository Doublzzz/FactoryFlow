"""Transport-only synthetic contracts; no business database or live service."""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from factoryflow.modules.orders.adapters import chat_http
from fastapi import FastAPI
from pydantic import ValidationError

ID = "00000000-0000-4000-8000-000000000001"
READING = {
    "customer_name": None,
    "order_number": "SYN-1",
    "lines": [{"quantity": "02.500", "description": None}, {"quantity": None}, {}],
}
BODY = {"client": "codex", "conversation_id": "synthetic", "extraction_id": ID}


@pytest.mark.parametrize(
    "reading",
    [
        {"lines": None},
        {"lines": [{}] * 201},
        {"lines": [{"quantity": 2.5}]},
        {"lines": [{"unit": "x" * 41}]},
        {"lines": [], "extra": None},
        {"lines": [{"source_amount": 1}]},
        {"lines": [], "printed_total_amount": 12.5},
        {"lines": [], "printed_rows": [{"ordinal": 0}]},
        {"lines": [], "customer_name": 1},
        {},
    ],
)
def test_reading_dto_rejects_invalid_values(reading):
    with pytest.raises(ValidationError):
        chat_http.Prepare.model_validate({**BODY, "agent_reading": reading})


def test_prepare_dto_preserves_raw_values():
    body = chat_http.Prepare.model_validate({**BODY, "agent_reading": READING})
    assert body.agent_reading.model_dump(exclude_unset=True) == READING


def test_printed_rows_and_totals_remain_independent_of_proposed_lines():
    reading = {
        "printed_total_quantity": "02.500",
        "printed_total_amount": "20.00",
        "printed_line_count": 2,
        "printed_rows": [{"ordinal": 2, "due_date": "2026-12-02", "source_amount": "16.00"}],
        "lines": [{"quantity": "2.5", "source_amount": "20.00"}],
    }
    body = chat_http.Prepare.model_validate({**BODY, "agent_reading": reading})
    assert body.agent_reading.model_dump(exclude_unset=True) == reading


@pytest.mark.parametrize("reading", [None, READING])
def test_prepare_forwards_only_present_reading_and_preserves_old_wire(monkeypatch, reading):
    calls = []
    card = {
        "prepared_id": ID,
        "source_id": ID,
        "extraction_id": ID,
        "client": "codex",
        "conversation_id": "synthetic",
        "text": "合成",
        "sha256": "a" * 64,
        "questions": [],
        "unresolved_questions": [],
        "ready": False,
        "created_at": "2026-11-19T00:00:00Z",
        "expires_at": "2026-11-19T01:00:00Z",
        "order": {"due_date": None},
    }

    def prepare(actor, **kwargs):
        calls.append(kwargs)
        return {**card, **({"dual_read": {"status": "synthetic"}} if reading else {})}

    runtime = SimpleNamespace(chat_orders=SimpleNamespace(prepare=prepare))
    monkeypatch.setattr(chat_http, "services", lambda request: runtime)
    monkeypatch.setattr(chat_http, "chat_user", lambda runtime, auth: (None, None))
    app = FastAPI()
    app.include_router(chat_http.router)

    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://synthetic"
        ) as client:
            return await client.post(
                "/chat-orders/prepare", json={**BODY, "agent_reading": reading}
            )

    response = asyncio.run(send())
    assert response.status_code == 200, response.text
    if reading is None:
        assert "agent_reading" not in calls[0]
        assert "dual_read" not in response.json()
    else:
        assert calls[0]["agent_reading"] == READING
        assert response.json()["dual_read"] == {"status": "synthetic"}
    assert response.json()["order"] == {"due_date": None}


def test_receive_drops_upstream_fields_before_http_serialization():
    source = {
        "source_id": ID,
        "original_sha256": "a" * 64,
        "local_reading": {"quantity": "private"},
        "text": "private",
    }
    runtime = SimpleNamespace(
        extraction=SimpleNamespace(
            upload=lambda *args: source,
            summary=lambda *args: {
                "order_id": None,
                "extraction_id": ID,
                "extraction_status": "ready",
            },
        )
    )
    actor = SimpleNamespace(organization_id=UUID(ID))
    value = chat_http.receive(runtime, actor, "synthetic.pdf", "application/pdf", b"x", "a" * 64)
    assert set(value) == set(chat_http.Received.model_fields)
    assert value["status"] == "pending_confirmation"
