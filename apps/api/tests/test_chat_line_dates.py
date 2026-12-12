"""Synthetic phone line-date and open-quantity contracts on disposable PostgreSQL."""

import copy
from uuid import UUID, uuid4

import pytest
from factoryflow.modules.orders.adapters.chat_repository import ChatRepository
from test_chat_http_v2 import SCOPE, rejected
from test_chat_mobile_cycle import counts, prepare, relay
from test_chat_mobile_cycle import mobile as mobile  # noqa: F401 - shared synthetic fixture
from test_chat_mobile_cycle import web as web  # noqa: F401 - synthetic fixture dependency


@pytest.fixture
def dated(mobile):
    lines = [
        {
            "item_code": "SYN-SPLIT",
            "description": "SYN-SPLIT",
            "quantity": "10",
            "unit": "PCS",
            "source_unit_price": None,
            "source_amount": None,
            "due_date": due,
        }
        for due in ("2026-12-15", "2026-12-22")
    ]
    mobile.candidate.update(lines=copy.deepcopy(lines))
    mobile.reading.update(
        lines=copy.deepcopy(lines),
        printed_total_quantity="20",
        printed_total_amount=None,
        printed_rows=[
            {
                "ordinal": i,
                "item_code": line["item_code"],
                "quantity": line["quantity"],
                "due_date": line["due_date"],
            }
            for i, line in enumerate(lines, 1)
        ],
    )
    mobile.original = mobile.receive_mobile(b"synthetic-line-dates")
    return mobile


def dates(card):
    return [line.get("due_date") for line in card["order"]["lines"]]


def test_phone_first_card_split_dates_single_and_multi_change_persist_evidence(dated):
    first = prepare(
        dated,
        agent_reading=dated.reading,
        row_edits=[
            {"line_number": 1, "due_date": "2026-12-16"},
            {"line_number": 2, "due_date": "2026-12-23"},
        ],
    )
    assert first["ready"] and len(first["order"]["lines"]) == 2
    assert "交期：见各行明细" in first["text"]
    assert dates(first) == ["2026-12-16", "2026-12-23"]
    assert '第 1 行交期："2026-12-15" → "2026-12-16"' in first["text"]
    assert '第 2 行交期："2026-12-22" → "2026-12-23"' in first["text"]
    assert first["dual_read"]["agent_reading"] == dated.reading and counts(dated) == (0, 0)
    retry = prepare(dated)
    assert retry == first
    second = prepare(
        dated,
        previous_id=first["prepared_id"],
        row_edits=[{"line_number": 2, "due_date": "2026-12-24"}],
    )
    assert dates(second) == ["2026-12-16", "2026-12-24"] and second["ready"]
    rejected(relay(dated, first), "CHAT_SUPERSEDED")
    result = relay(dated, second)
    assert result.status_code == 200, result.text
    receipt = result.json()
    detail = dated.call(
        "GET",
        "/lookup",
        params={
            "customer_id": dated.pg.customer_id,
            "order_number": dated.reading["order_number"],
        },
    )
    assert detail.status_code == 200, detail.text
    assert [row["due_date"] for row in detail.json()["lines"]] == dates(second)
    saved = dated.pg.runtime.orders.evidence(dated.pg.actor, UUID(receipt["revision_id"]))[
        "content"
    ]
    assert [row["due_date"] for row in saved["order"]["lines"]] == dates(second)
    assert saved["mobile_confirmation"]["dual_read"] == first["dual_read"]
    assert relay(dated, second).json() == receipt and counts(dated) == (1, 1)


def test_explicit_date_conflict_is_specific_and_can_reply_with_a_third_date(dated):
    dated.reading["lines"][1]["due_date"] = "2026-12-23"
    first = prepare(dated, agent_reading=dated.reading)
    assert not first["ready"]
    assert [(q["code"], q["field"]) for q in first["unresolved_questions"]] == [
        ("READING_CONFLICT", "lines.1.due_date")
    ]
    assert "第 2 行交期" in first["unresolved_questions"][0]["prompt"]
    rejected(relay(dated, first), "CHAT_QUESTIONS_UNRESOLVED")
    response = dated.call(
        "POST",
        "/prepare",
        json={
            **SCOPE,
            "extraction_id": dated.original["extraction_id"],
            "previous_id": first["prepared_id"],
            "answers": [
                {
                    "code": "READING_CONFLICT",
                    "field": "lines.1.due_date",
                    "answer": "交期改成2026-12-24",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    chosen = response.json()
    assert chosen["ready"] and dates(chosen) == ["2026-12-15", "2026-12-24"]
    assert chosen["dual_read"] == first["dual_read"]
    assert prepare(dated) == chosen
    assert relay(dated, chosen).status_code == 200


def test_two_unaligned_repeated_date_rows_require_specific_choices(dated):
    for line, due in zip(dated.reading["lines"], ("2026-12-17", "2026-12-24"), strict=True):
        line["due_date"] = due
    first = prepare(dated, agent_reading=dated.reading)
    assert not first["ready"]
    assert {q["field"] for q in first["unresolved_questions"]} == {
        "lines.0.due_date",
        "lines.1.due_date",
    }
    chosen = prepare(
        dated,
        previous_id=first["prepared_id"],
        row_edits=[
            {"line_number": 1, "due_date": "2026-12-18"},
            {"line_number": 2, "due_date": "2026-12-25"},
        ],
    )
    assert chosen["ready"] and dates(chosen) == ["2026-12-18", "2026-12-25"]
    assert prepare(dated) == chosen and counts(dated) == (0, 0)


@pytest.mark.parametrize("bad", ["2026-02-30", "下周", "2026-13-3", ""])
def test_invalid_line_date_blocks_until_corrected_or_explicitly_cleared(dated, bad):
    first = prepare(
        dated, agent_reading=dated.reading, row_edits=[{"line_number": 1, "due_date": bad}]
    )
    assert not first["ready"]
    assert any(q["field"] == "lines.0.due_date" for q in first["unresolved_questions"])
    fixed = prepare(
        dated, previous_id=first["prepared_id"], row_edits=[{"line_number": 1, "due_date": None}]
    )
    assert fixed["ready"] and dates(fixed) == [None, "2026-12-22"]
    assert fixed["dual_read"] == first["dual_read"]


def test_no_line_dates_does_not_add_questions_or_null_fields(mobile):
    first = prepare(mobile, agent_reading=mobile.reading)
    assert first["ready"] and not first["questions"]
    assert all("due_date" not in line for line in first["order"]["lines"])
    assert all("due_date" not in line for line in first["dual_read"]["agent_reading"]["lines"])
    assert prepare(mobile) == first


def test_whole_line_replacement_can_clear_one_date_and_change_another(mobile):
    first = prepare(
        mobile,
        agent_reading=mobile.reading,
        row_edits=[
            {"line_number": 1, "due_date": "2026-12-15"},
            {"line_number": 2, "due_date": "2026-12-22"},
        ],
    )
    lines = copy.deepcopy(first["order"]["lines"])
    lines[0].pop("due_date")
    lines[1]["due_date"] = "2026-12-24"
    second = prepare(mobile, previous_id=first["prepared_id"], changes={"lines": lines})
    assert second["ready"] and dates(second) == [None, "2026-12-24"]
    assert second["dual_read"] == first["dual_read"] and prepare(mobile) == second
    receipt = relay(mobile, second).json()
    current = mobile.pg.runtime.orders.detail(mobile.pg.actor, UUID(receipt["order_id"]))
    assert [line["due_date"] for line in current["lines"]] == [None, "2026-12-24"]


def test_short_closed_projection_excludes_completed_and_reopen_restores_duplicate(pg):
    body = {
        "customer_id": pg.customer_id,
        "order_number": "SYN-SHORT-MOBILE",
        "business_date": "2026-12-11",
        "currency": "CNY",
        "lines": [{"description": "Synthetic closure part", "quantity": "10", "unit": "PCS"}],
    }
    result = pg.runtime.orders.confirm(pg.actor, uuid4(), body)
    detail = pg.runtime.orders.detail(pg.actor, UUID(result["order_id"]))
    line = detail["lines"][0]
    delivered = pg.api.command(
        "/api/v1/deliveries",
        {
            "order_id": detail["id"],
            "customer_id": pg.customer_id,
            "revision_id": detail["revision_id"],
            "expected_version": detail["version"],
            "delivery_date": "2026-12-11",
            "lines": [{"order_line_id": line["id"], "quantity": "8"}],
        },
    )
    assert delivered.status_code == 200, delivered.text
    candidate = [{"description": "Synthetic closure part", "quantity": "2", "unit": "PCS"}]

    def duplicates(number):
        with pg.owner.connect() as conn:
            return ChatRepository(conn).context(pg.actor, pg.customer_id, number, candidate)[1]

    assert duplicates("SYN-SHORT-MOBILE") == ["SYN-SHORT-MOBILE"]
    assert duplicates("SYN-NEW-NUMBER") == ["SYN-SHORT-MOBILE"]
    close = pg.api.command(
        f"/api/v1/orders/{detail['id']}/short-closures",
        {
            "order_line_id": line["id"],
            "quantity": "2",
            "expected_version": 2,
            "reason": "Synthetic closure",
            "business_date": "2026-12-11",
        },
    )
    assert close.status_code == 200, close.text
    assert duplicates("SYN-SHORT-MOBILE") == []
    assert duplicates("SYN-NEW-NUMBER") == []
    reopen = pg.api.command(
        f"/api/v1/fulfillment-adjustments/{close.json()['id']}/reverse",
        {"reason": "Synthetic reopen", "business_date": "2026-12-12"},
    )
    assert reopen.status_code == 200, reopen.text
    assert duplicates("SYN-SHORT-MOBILE") == ["SYN-SHORT-MOBILE"]
    assert duplicates("SYN-NEW-NUMBER") == ["SYN-SHORT-MOBILE"]


def test_header_date_applies_only_to_missing_rows_when_posted(mobile):
    first = prepare(
        mobile, agent_reading=mobile.reading, row_edits=[{"line_number": 2, "due_date": None}]
    )
    assert first["ready"] and "due_date" not in first["order"]["lines"][0]
    assert first["order"]["lines"][1]["due_date"] is None
    result = relay(mobile, first)
    assert result.status_code == 200, result.text
    current = mobile.pg.runtime.orders.detail(mobile.pg.actor, UUID(result.json()["order_id"]))
    assert [line["due_date"] for line in current["lines"]] == ["2026-12-01", None]
    assert relay(mobile, first).json() == result.json() and counts(mobile) == (1, 1)
