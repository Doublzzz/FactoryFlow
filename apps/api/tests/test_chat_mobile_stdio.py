"""Opt-in real stdio/TCP/PG mobile test, using only disposable synthetic fixtures."""

import asyncio
import base64
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest
from test_chat_http_v2 import IMAGE, SCOPE
from test_chat_mobile_cycle import counts
from test_chat_mobile_cycle import mobile as mobile  # noqa: F401 - synthetic fixture
from test_chat_mobile_cycle import web as web  # noqa: F401 - synthetic fixture dependency


@pytest.mark.parametrize("dates", ["undated", "whole_order", "per_line"])
def test_mobile_stdio_restart_lookup_and_confirmation(mobile, tmp_path, dates):
    mcp = pytest.importorskip("mcp")
    python = os.environ.get("FACTORYFLOW_MCP_TEST_PYTHON")
    if not python:
        pytest.skip("Set FACTORYFLOW_MCP_TEST_PYTHON for the prepared local MCP environment")
    import uvicorn
    from mcp.client.stdio import StdioServerParameters

    source_content = IMAGE + b"mobile-cycle"
    scheduled = dates == "per_line"
    if dates == "undated":
        mobile.reading.pop("due_date")
        mobile.candidate.pop("due_date")
        source_content = IMAGE + b"stdio-no-date"
        mobile.original = mobile.receive_mobile(content=source_content)
    if scheduled:
        for index, due in enumerate(("2026-12-15", "2026-12-22")):
            mobile.reading["lines"][index]["due_date"] = due
            mobile.candidate["lines"][index]["due_date"] = due
        source_content = IMAGE + b"stdio-line-dates"
        mobile.original = mobile.receive_mobile(content=source_content)

    # Explicit ephemeral loopback listener; never start the installed FF service.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(mobile.pg.app, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    config = {
        "api_url": origin,
        "credential": mobile.credentials["credential"],
        **SCOPE,
        "inbox": str(tmp_path),
    }
    pairing = {
        "api_url": origin,
        "approval_credential": mobile.credentials["approval_credential"],
        **SCOPE,
    }
    config_path = tmp_path / "chat.json"
    relay_path = tmp_path / "paired-client.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    relay_path.write_text(json.dumps(pairing), encoding="utf-8")
    # Credentials stay in the fixture's temporary root and never enter evidence.
    params = StdioServerParameters(
        command=python,
        args=[
            "-m",
            "factoryflow_mcp.chat_orders",
            "--config",
            str(config_path),
            "--client-relay-file",
            str(relay_path),
        ],
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "mcp" / "src")},
    )

    async def call(client, name, arguments):
        result = await client.call_tool(name, arguments)
        assert not result.is_error, result.content
        return result.structured_content

    async def run():
        async with mcp.Client(params, read_timeout_seconds=30) as client:
            preflight = await call(
                client, "factoryflow_chat_find_customers", {"q": "Synthetic", "check_reply": True}
            )
            assert preflight["reply_status"] == "paired"
            assert mobile.pg.customer_id in {row["id"] for row in preflight["items"]}
            assert "pair_id" not in preflight and "ffapprove_" not in str(preflight)
            received = await call(
                client,
                "factoryflow_chat_receive_original",
                {
                    "filename": "synthetic-mobile.png",
                    "content_base64": base64.b64encode(source_content).decode(),
                },
            )
            first = await call(
                client,
                "factoryflow_chat_prepare_order",
                {
                    "extraction_id": received["extraction_id"],
                    "agent_reading": mobile.reading,
                    "customer_id": mobile.pg.customer_id,
                    "row_edits": [
                        {"line_number": 1, "item_name": "合成件甲首条改名"},
                        {"line_number": 2, "item_name": "合成件乙首条改名"},
                    ],
                },
            )
            second = await call(
                client,
                "factoryflow_chat_prepare_order",
                {
                    "extraction_id": received["extraction_id"],
                    "previous_id": first["prepared_id"],
                    "row_edits": [
                        {
                            "line_number": 1,
                            "specification": "SYN-A",
                            **({"due_date": "2026-12-16"} if scheduled else {}),
                        },
                        {
                            "line_number": 2,
                            "specification": "SYN-B",
                            **({"due_date": "2026-12-23"} if scheduled else {}),
                        },
                    ],
                },
            )
            assert second["ready"] and second["dual_read"]["agent_reading"] == mobile.reading
            old = await client.call_tool(
                "factoryflow_chat_confirm_order",
                {
                    "prepared_id": first["prepared_id"],
                    "displayed_text": first["text"],
                    "user_reply": "确认这张",
                },
            )
            assert old.is_error and "CHAT_SUPERSEDED" in str(old.content)
            # Simulated human reply, then discard the tool return and close stdio.
            await call(
                client,
                "factoryflow_chat_confirm_order",
                {
                    "prepared_id": second["prepared_id"],
                    "displayed_text": second["text"],
                    "user_reply": "确认这张",
                },
            )
        async with mcp.Client(params, read_timeout_seconds=30) as client:
            checked = await call(
                client,
                "factoryflow_chat_check_order",
                {
                    "prepared_id": second["prepared_id"],
                },
            )
            assert checked["outcome"] == "confirmed"
            detail = await call(
                client,
                "factoryflow_chat_lookup_order",
                {
                    "customer_id": mobile.pg.customer_id,
                    "order_number": "SYN-MOBILE-CYCLE",
                },
            )
            assert detail["id"] == checked["command_result"]["order_id"]
            assert [line["source_amount"] for line in detail["lines"]] == ["30.00", "28.00"]
            assert [line["due_date"] for line in detail["lines"]] == (
                ["2026-12-16", "2026-12-23"]
                if scheduled
                else ["2026-12-01", "2026-12-01"]
                if dates == "whole_order"
                else [None, None]
            )
            received = await call(
                client,
                "factoryflow_chat_receive_original",
                {
                    "filename": "synthetic-mobile.png",
                    "content_base64": base64.b64encode(source_content).decode(),
                },
            )
            assert received["status"] == "already_confirmed"
            assert received["order_id"] == detail["id"]

    try:
        for _ in range(500):
            if server.started:
                break
            if not thread.is_alive():
                pytest.fail("Synthetic loopback server failed to start")
            time.sleep(0.01)
        assert server.started
        asyncio.run(run())
        assert counts(mobile) == (1, 1)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        assert not thread.is_alive(), "Synthetic loopback server failed to stop"
