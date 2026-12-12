import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from io import StringIO
from pathlib import Path

import httpx
import pytest
from mcp import Client

from factoryflow_mcp.api import ReadError
from factoryflow_mcp.chat_orders import ChatConfig, ChatWorkflow, create_chat_server

ID = "00000000-0000-4000-8000-000000000001"
CONTENT = b"%PDF-synthetic order original"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
TEXT = "客户：合成客户\n1. 数量：2.50 kg；单价：未填\n需要你确认的问题：\n无"
CARD = hashlib.sha256(TEXT.encode()).hexdigest()
READING = {
    "customer_name": "合成客户",
    "order_number": None,
    "business_date": "2026-11-19",
    "due_date": None,
    "currency": "CNY",
    "lines": [
        {
            "item_code": None,
            "item_name": "合成件",
            "specification": None,
            "description": None,
            "quantity": "02.500",
            "unit": "kg",
            "source_unit_price": None,
        },
        {"quantity": None},
    ],
}


def config(tmp_path):
    return ChatConfig(
        "http://127.0.0.1:18123",
        "ffchat_" + "x" * 64,
        "workbuddy",
        "synthetic-conversation",
        str(tmp_path),
    )


class Upstream:
    def __init__(self):
        self.calls = []
        self.lose_confirm = False

    def __call__(self, request):
        self.calls.append(request)
        assert request.headers["Authorization"] == "Bearer ffchat_" + "x" * 64
        assert not request.headers.get("Cookie")
        path = request.url.path
        if path.endswith("/originals"):
            assert request.content == CONTENT
            assert request.headers["X-Content-Sha256"] == DIGEST
            assert request.headers["X-Filename"] == "%E5%90%88%E6%88%90.pdf"
            return httpx.Response(
                200,
                json={
                    "source_id": ID,
                    "extraction_id": ID,
                    "original_sha256": DIGEST,
                    "status": "pending_confirmation",
                },
            )
        if path.endswith("/prepare"):
            body = json.loads(request.content)
            assert body["client"] == "workbuddy"
            assert body["conversation_id"] == "synthetic-conversation"
            return httpx.Response(
                200,
                json={
                    "prepared_id": ID,
                    "text": TEXT,
                    "sha256": CARD,
                    "ready": True,
                    "questions": [],
                    "unresolved_questions": [],
                },
            )
        if path.endswith("/confirm"):
            assert json.loads(request.content) == {
                "client": "workbuddy",
                "conversation_id": "synthetic-conversation",
                "card_sha256": CARD,
            }
            if self.lose_confirm:
                raise httpx.ReadError("synthetic dropped response", request=request)
            return httpx.Response(409, json={"code": "HUMAN_APPROVAL_REQUIRED"})
        if path.endswith("/receipt"):
            assert request.url.params["conversation_id"] == "synthetic-conversation"
            return httpx.Response(200, json={"status": "not_confirmed", "prepared_id": ID})
        if path.endswith("/customers"):
            assert request.url.params["q"] == "合成"
            return httpx.Response(
                200, json={"items": [{"id": ID, "full_name": "合成客户"}], "next_cursor": None}
            )
        if path.endswith("/lookup"):
            assert request.method == "GET"
            assert dict(request.url.params) == {"customer_id": ID, "order_number": "SYN-MOBILE-001"}
            return httpx.Response(200, json={"id": ID, "lines": [], "status": "active"})
        raise AssertionError(path)


@pytest.mark.parametrize(
    "field,value",
    [
        ("api_url", "https://127.0.0.1:18123"),
        ("api_url", "http://localhost:18123"),
        ("api_url", "http://127.0.0.1"),
        ("api_url", "http://127.0.0.1:18123/evil"),
        ("api_url", "http://user@127.0.0.1:18123"),
        ("client", "trusted_host"),
        ("conversation_id", ""),
        ("credential", "ffapprove_" + "x" * 64),
    ],
)
def test_reject_unsafe_configuration(tmp_path, field, value):
    with pytest.raises(ValueError):
        replace(config(tmp_path), **{field: value})


def test_reject_approval_secret_in_config_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "api_url": "http://127.0.0.1:18123",
                "credential": "ffchat_" + "x" * 64,
                "approval_credential": "must-never-be-given-to-agent",
                "client": "codex",
                "conversation_id": "a",
                "inbox": str(tmp_path),
            }
        )
    )
    with pytest.raises(ValueError, match="INVALID_CHAT_CONFIG"):
        ChatConfig.load(path)


def test_original_bytes_card_and_fixed_binding(tmp_path):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    (tmp_path / "合成.pdf").write_bytes(CONTENT)
    assert flow.receive("合成.pdf", expected_sha256=DIGEST)["original_sha256"] == DIGEST
    assert (
        flow.prepare(
            ID,
            customer_id=ID,
            agent_reading=READING,
            changes={
                "lines": [
                    {"item_name": "合成件", "quantity": "3.00", "unit": "kg"},
                    {"item_name": "合成线", "quantity": "2", "unit": "件"},
                ]
            },
        )["text"]
        == TEXT
    )
    prepared = json.loads(upstream.calls[-1].content)
    assert prepared["customer_id"] == ID and "previous_id" not in prepared
    assert prepared["agent_reading"]["lines"][0]["quantity"] == "02.500"
    assert prepared["changes"]["lines"][0]["quantity"] == "3.00"
    assert flow.find_customers("合成")["items"][0]["id"] == ID
    assert not any(r.url.path.endswith("/confirm") for r in upstream.calls)
    assert "ffchat_" not in repr(config(tmp_path))


def test_rejection_or_lost_confirm_never_automatically_replays(tmp_path):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    with pytest.raises(ReadError, match="REJECTED_STOP_CHECK_RECEIPT"):
        flow.confirm(ID, CARD)
    upstream.lose_confirm = True
    with pytest.raises(ReadError, match="UNAVAILABLE_CHECK_RECEIPT"):
        flow.confirm(ID, CARD)
    assert flow.receipt(ID)["status"] == "not_confirmed"
    assert len([r for r in upstream.calls if r.url.path.endswith("/confirm")]) == 2


def test_source_digest_and_card_integrity_fail_closed(tmp_path):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    with pytest.raises(ReadError, match="ORIGINAL_DIGEST_MISMATCH"):
        flow.receive("合成.pdf", base64.b64encode(CONTENT).decode(), "0" * 64)
    assert not upstream.calls

    def tampered(request):
        result = upstream(request).json()
        result["text"] = TEXT + "changed"
        return httpx.Response(200, json=result)

    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(tampered))
    with pytest.raises(ReadError, match="CARD_INTEGRITY_MISMATCH"):
        flow.prepare(ID)


@pytest.mark.parametrize("code", ["CHAT_HUMAN_APPROVAL_REQUIRED", "CHAT_PREPARED_EXPIRED"])
def test_review_errors_return_only_known_code(tmp_path, code):
    def refused(request):
        return httpx.Response(409, json={"code": code, "message": "private upstream body"})

    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(refused))
    with pytest.raises(ReadError) as raised:
        flow.confirm(ID, CARD)
    assert str(raised.value) == code


@pytest.mark.parametrize(
    "code,status,phrase",
    [
        ("CHAT_PREPARED_EXPIRED", 409, "重新 prepare"),
        ("CHAT_SUPERSEDED", 409, "最新草稿"),
        ("ORDER_NOT_FOUND", 404, "不证明原图是新单"),
    ],
)
def test_mcp_errors_include_bounded_recovery_without_private_body(tmp_path, code, status, phrase):
    server = create_chat_server(
        config(tmp_path),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                status, json={"code": code, "message": "private upstream body"}
            )
        ),
    )

    async def run():
        async with Client(server) as client:
            result = await client.call_tool(
                "factoryflow_chat_lookup_order",
                {
                    "customer_id": ID,
                    "order_number": "SYN-MOBILE-001",
                },
            )
            assert result.is_error
            rendered = str(result.content)
            assert code in rendered and phrase in rendered
            assert "private upstream body" not in rendered

    asyncio.run(run())


@pytest.mark.parametrize("filename", ["../合成.pdf", "C:\\合成.pdf", "CON.pdf", "bad.txt"])
def test_source_path_rejected_before_network(tmp_path, filename):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    with pytest.raises(ValueError):
        flow.receive(filename, base64.b64encode(CONTENT).decode())
    assert not upstream.calls


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("paired", "paired"),
        ("host", "host_callback_required"),
        ("missing", "unsupported"),
        ("revoked", "credentials_rejected"),
        ("other", "pair_mismatch"),
        ("invalid", "unavailable"),
        ("timeout", "unavailable"),
        ("redirect", "unavailable"),
    ],
)
def test_customer_probe_checks_both_roles_without_confirmation_or_disclosure(
    tmp_path, case, status
):
    calls = []
    relay = "ffapprove_" + "y" * 64

    def upstream(request):
        path = request.url.path
        calls.append(path)
        assert request.method == "GET" and request.url.host == "127.0.0.1"
        is_reply = path.endswith("/connection/approval")
        key = relay if is_reply else config(tmp_path).credential
        assert request.headers["authorization"] == "Bearer " + key
        if path.endswith("/customers"):
            return httpx.Response(200, json={"items": [{"id": ID}], "next_cursor": None})
        assert path.endswith(("/connection/order", "/connection/approval"))
        assert not request.url.query and not request.content
        if is_reply:
            if case == "missing":
                return httpx.Response(404)
            if case == "revoked":
                return httpx.Response(401, json={"detail": relay})
            if case == "other":
                return httpx.Response(200, json={"pair_id": ID[:-1] + "2"})
            if case == "invalid":
                return httpx.Response(200, json={"pair_id": None})
            if case == "timeout":
                raise httpx.ReadTimeout("hidden", request=request)
            if case == "redirect":
                return httpx.Response(302, headers={"location": "https://example.invalid/"})
        return httpx.Response(200, json={"pair_id": ID})

    server = create_chat_server(
        config(tmp_path),
        transport=httpx.MockTransport(upstream),
        relay_credential=relay if case != "host" else None,
    )

    async def run():
        async with Client(server) as client:
            name = "factoryflow_chat_find_customers"
            plain = await client.call_tool(name, {"q": "Synthetic"})
            assert "reply_status" not in plain.structured_content
            assert calls == ["/api/v1/chat-orders/customers"]
            result = await client.call_tool(name, {"q": "Synthetic", "check_reply": True})
            assert not result.is_error
            assert result.structured_content == {
                "items": [{"id": ID}],
                "next_cursor": None,
                "reply_status": status,
            }
            assert "pair_id" not in str(result) and relay not in str(result)
            assert len(calls) == (2 if case == "host" else 4)

    asyncio.run(run())


def test_mcp_protocol_exposes_only_order_tools_and_no_reply_claim(tmp_path):
    upstream = Upstream()
    server = create_chat_server(config(tmp_path), transport=httpx.MockTransport(upstream))

    async def run():
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            by_name = {tool.name: tool for tool in tools}
            assert set(by_name) == {
                "factoryflow_chat_receive_original",
                "factoryflow_chat_prepare_order",
                "factoryflow_chat_find_customers",
                "factoryflow_chat_lookup_order",
                "factoryflow_chat_confirm_order",
                "factoryflow_chat_check_order",
            }
            schema = json.dumps([tool.input_schema for tool in tools])
            assert "approval_credential" not in schema and '"reply"' not in schema
            lookup = by_name["factoryflow_chat_lookup_order"]
            assert lookup.annotations.read_only_hint is True
            found = await client.call_tool(
                lookup.name, {"customer_id": ID, "order_number": "SYN-MOBILE-001"}
            )
            assert not found.is_error and found.structured_content["id"] == ID
            receive = by_name["factoryflow_chat_receive_original"]
            assert "content_base64" in receive.description
            received = await client.call_tool(
                receive.name,
                {"filename": "合成.pdf", "content_base64": base64.b64encode(CONTENT).decode()},
            )
            assert received.structured_content["original_sha256"] == DIGEST
            assert not any(tmp_path.iterdir())
            assert "逐字原样" in by_name["factoryflow_chat_prepare_order"].description
            assert (
                "agent_reading"
                in by_name["factoryflow_chat_prepare_order"].input_schema["properties"]
            )
            edits = [{"line_number": 2, "item_name": "合成件（改名）"}]
            before = len(upstream.calls)
            typo = await client.call_tool(
                "factoryflow_chat_prepare_order", {"extraction_id": ID, "row_changes": edits}
            )
            assert typo.is_error and len(upstream.calls) == before
            first = await client.call_tool(
                "factoryflow_chat_prepare_order",
                {
                    "extraction_id": ID,
                    "agent_reading": READING,
                    "customer_id": ID,
                    "row_edits": edits,
                },
            )
            assert not first.is_error
            body = json.loads(upstream.calls[-1].content)
            assert body["row_edits"] == edits and body["agent_reading"] == READING
            assert "previous_id" not in body and "changes" not in body
            result = await client.call_tool(
                "factoryflow_chat_prepare_order",
                {
                    "extraction_id": ID,
                    "previous_id": ID,
                    "agent_reading": READING,
                    "answers": [
                        {"code": "NEW_CUSTOMER", "field": "customer_id", "answer": "已核对"}
                    ],
                },
            )
            assert not result.is_error
            assert result.structured_content["text"] == TEXT
            assert len(result.content) == 1
            assert result.content[0].type == "text"
            assert result.content[0].text == TEXT
            assert result.structured_content["sha256"] == CARD
            assert json.loads(upstream.calls[-1].content)["agent_reading"] == READING
            refused = await client.call_tool(
                "factoryflow_chat_confirm_order", {"prepared_id": ID, "card_sha256": CARD}
            )
            assert refused.is_error
            receipt = await client.call_tool("factoryflow_chat_check_order", {"prepared_id": ID})
            assert not receipt.is_error

    asyncio.run(run())


@pytest.mark.parametrize(
    "answers",
    [
        {"NEW_CUSTOMER": "yes"},
        [{"code": "NEW_CUSTOMER", "field": "customer_id"}],
        [{"code": "NEW_CUSTOMER", "field": "customer_id", "answer": 42}],
        [{"code": "NEW_CUSTOMER", "field": "customer_id", "answer": "yes", "trusted": True}],
    ],
)
def test_answers_rejected_before_network(tmp_path, answers):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    with pytest.raises(ValueError):
        flow.prepare(ID, answers=answers)
    assert not upstream.calls


def test_actual_backend_prepare_dto_accepts_transmitted_answer_list(tmp_path):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    flow.prepare(
        ID,
        previous_id=ID,
        answers=[{"code": "NEW_CUSTOMER", "field": "customer_id", "answer": "已核对原件"}],
        agent_reading=READING,
    )
    root = Path(__file__).resolve().parents[3]
    # Validate the actual transmitted body against the owning API's real DTO,
    # using the candidate API environment; no DB, HTTP server or credentials.
    interpreter = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    result = subprocess.run(
        [
            os.environ.get("FACTORYFLOW_API_TEST_PYTHON", str(root / ".venv" / interpreter)),
            "-c",
            "import sys; from factoryflow.modules.orders.adapters.chat_http import Prepare; "
            "body=Prepare.model_validate_json(sys.stdin.read()); "
            "assert body.answers[0].answer=='已核对原件'; "
            "assert body.agent_reading.lines[0].quantity=='02.500'; "
            "assert body.agent_reading.lines[1].quantity is None; print('backend-dto-ok')",
        ],
        input=upstream.calls[0].content,
        capture_output=True,
        cwd=root,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert result.stdout.strip() == b"backend-dto-ok"


def test_once_prepare_keeps_json_and_uses_same_answer_validation(tmp_path, monkeypatch, capsys):
    from factoryflow_mcp import chat_orders

    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(chat_orders.ChatConfig, "load", lambda _: config(tmp_path))
    monkeypatch.setattr(chat_orders, "ChatWorkflow", lambda _: flow)
    monkeypatch.setattr(sys, "argv", ["chat_orders", "--config", "unused", "--once", "prepare"])
    monkeypatch.setattr(
        sys,
        "stdin",
        StringIO(
            json.dumps(
                {
                    "extraction_id": ID,
                    "previous_id": ID,
                    "agent_reading": READING,
                    "answers": [
                        {"code": "NEW_CUSTOMER", "field": "customer_id", "answer": "已核对"}
                    ],
                }
            )
        ),
    )
    chat_orders.main()
    result = json.loads(capsys.readouterr().out)
    assert result["text"] == TEXT and result["sha256"] == CARD
    assert isinstance(json.loads(upstream.calls[0].content)["answers"], list)
    assert json.loads(upstream.calls[0].content)["agent_reading"] == READING


def test_agent_reading_preserves_strings_nulls_and_line_positions(tmp_path):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    flow.prepare(ID, agent_reading=READING)
    assert json.loads(upstream.calls[-1].content)["agent_reading"] == READING
    flow.prepare(ID, agent_reading=None)
    assert "agent_reading" not in json.loads(upstream.calls[-1].content)


def test_prepare_passes_printed_evidence_unchanged(tmp_path):
    reading = {
        "printed_total_quantity": "3.00",
        "printed_total_amount": "6.00",
        "printed_rows": [{"ordinal": 1, "work_order": "SYN-21", "source_amount": "6.00"}],
        "lines": [{"quantity": "3", "source_unit_price": "2", "source_amount": "6.00"}],
    }
    upstream = Upstream()
    ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream)).prepare(
        ID, agent_reading=reading
    )
    assert json.loads(upstream.calls[-1].content)["agent_reading"] == reading


def test_line_dates_and_multi_reschedule_preserve_original_reading(tmp_path):
    reading = {
        "lines": [
            {"item_code": "SYN-SPLIT", "quantity": "10", "due_date": "2026-12-15"},
            {"item_code": "SYN-SPLIT", "quantity": "10", "due_date": "2026-12-22"},
        ]
    }
    edits = [{"line_number": 1, "due_date": "2026-12-16"}, {"line_number": 2, "due_date": None}]
    upstream = Upstream()
    ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream)).prepare(
        ID, agent_reading=reading, row_edits=edits
    )
    body = json.loads(upstream.calls[-1].content)
    assert body["agent_reading"] == reading and body["row_edits"] == edits


def test_paired_client_forwards_the_reply_to_the_displayed_card():
    from factoryflow_mcp.chat_client_reply import relay_user_reply

    requests = []

    def receive(request):
        requests.append(request)
        body = json.loads(request.content)
        return httpx.Response(
            200, json={"prepared_id": ID, "card_sha256": CARD, "client": body["client"]}
        )

    event = dict(
        api_url="http://127.0.0.1:12345",
        approval_credential="ffapprove_" + "s" * 48,
        client="workbuddy",
        conversation_id="synthetic-current-task",
        prepared_id=ID,
        displayed_text=TEXT,
        author_role="user",
        reply_text="确认这张",
        transport=httpx.MockTransport(receive),
    )
    assert relay_user_reply(**{**event, "author_role": "assistant"}) is None
    assert relay_user_reply(**{**event, "reply_text": "改第 3 行"}) is None
    assert not requests
    assert relay_user_reply(**event)["card_sha256"] == CARD
    assert len(requests) == 1
    assert json.loads(requests[0].content) == {
        "card_sha256": CARD,
        "client": "workbuddy",
        "conversation_id": "synthetic-current-task",
        "user_reply": "确认这张",
    }


def test_paired_order_tool_forwards_only_confirmation_for_displayed_text(tmp_path):
    requests = []
    credential = "ffapprove_" + "s" * 48

    def receive(request):
        assert request.url.path == f"/api/v1/chat-orders/{ID}/confirm"
        assert request.headers["Authorization"] == "Bearer " + credential
        requests.append(json.loads(request.content))
        return httpx.Response(
            200, json={"prepared_id": ID, "client": "workbuddy", "card_sha256": CARD}
        )

    async def run():
        server = create_chat_server(
            config(tmp_path), relay_credential=credential, transport=httpx.MockTransport(receive)
        )
        async with Client(server) as client:
            name = "factoryflow_chat_confirm_order"
            call = {"prepared_id": ID, "displayed_text": TEXT}
            refused = await client.call_tool(name, {**call, "user_reply": "改第 3 行"})
            assert refused.is_error and requests == []
            result = await client.call_tool(name, {**call, "user_reply": "确认这张"})
            assert not result.is_error and result.structured_content["prepared_id"] == ID

    asyncio.run(run())
    assert requests == [
        {
            "client": "workbuddy",
            "conversation_id": "synthetic-conversation",
            "user_reply": "确认这张",
            "card_sha256": CARD,
        }
    ]


@pytest.mark.parametrize(
    "reading",
    [
        {"lines": None},
        {"lines": [{}] * 201},
        {"lines": [{"quantity": 2.5}]},
        {"lines": [{"description": "x" * 1603}]},
        {"lines": [], "trusted": True},
        {"lines": [{"source_amount": 1}]},
        {"lines": [], "printed_total_quantity": 4.5},
        {"lines": [], "customer_name": 1},
        {"lines": [], "order_number": "x" * 101},
        {},
    ],
)
def test_agent_reading_rejected_before_network(tmp_path, reading):
    upstream = Upstream()
    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    with pytest.raises(ValueError):
        flow.prepare(ID, agent_reading=reading)
    assert not upstream.calls


def test_original_response_hides_any_upstream_local_reading(tmp_path):
    def upstream(request):
        return httpx.Response(
            200,
            json={
                "source_id": ID,
                "extraction_id": ID,
                "original_sha256": DIGEST,
                "status": "pending_confirmation",
                "order_id": None,
                "local_reading": {"customer_name": "must stay hidden"},
                "text": "private",
            },
        )

    flow = ChatWorkflow(config(tmp_path), transport=httpx.MockTransport(upstream))
    value = flow.receive("合成.pdf", base64.b64encode(CONTENT).decode())
    assert set(value) == {"source_id", "extraction_id", "original_sha256", "status", "order_id"}


@pytest.mark.parametrize(
    "code", ["CHAT_READING_ALREADY_EXPOSED", "CHAT_READING_LOCKED", "CHAT_READING_ANSWER_MISMATCH"]
)
def test_reading_errors_are_explicit_and_sanitized(tmp_path, code):
    flow = ChatWorkflow(
        config(tmp_path),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(409, json={"code": code, "message": "private"})
        ),
    )
    with pytest.raises(ReadError) as raised:
        flow.prepare(ID, agent_reading=READING)
    assert str(raised.value) == code
