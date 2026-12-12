"""Frozen synthetic examples for agent-first drafts; no OCR/acceptance images."""

from copy import deepcopy

from factoryflow.modules.orders.application.chat_card import build_chat_card
from factoryflow.modules.orders.application.dual_read import compare_readings


def fixture():
    row = dict(
        item_code="SYN-A", item_name="合成件", quantity="2", unit="PCS", source_unit_price="3"
    )
    agent = dict(
        customer_name="合成客户",
        order_number="SYN-1",
        business_date="2026-12-02",
        currency="CNY",
        lines=[row],
    )
    return dict(
        status="ready",
        source_id="synthetic",
        pages=[dict(text="合成原件")],
        candidate=deepcopy(agent),
    ), agent


def test_printed_totals_with_matching_units_compare_as_numbers_and_keep_raw_evidence():
    extraction, agent = fixture()
    extraction["candidate"].update(printed_total_quantity="2", printed_total_amount="6")
    agent.update(printed_total_quantity="2 件", printed_total_amount="6.00 元")
    compared = compare_readings(extraction, agent)
    assert compared["questions"] == []
    assert compared["agent_reading"]["printed_total_amount"] == "6.00 元"
    assert compared["local_reading"]["printed_total_quantity"] == "2"

    agent.update(printed_total_quantity="2 公斤", printed_total_amount="6.00 美元")
    assert set(compare_readings(extraction, agent)["printed_evidence"]["disagreements"]) == {
        "printed_total_quantity",
        "printed_total_amount",
    }
    agent.update(printed_total_quantity="3 件", printed_total_amount="7 元")
    assert set(compare_readings(extraction, agent)["printed_evidence"]["disagreements"]) == {
        "printed_total_quantity",
        "printed_total_amount",
    }


def test_agent_rows_only_text_differences_notes_and_evidence_immutable():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["item_name"] = "误读"
    extraction["candidate"]["lines"].append(dict(item_code="OCR-ONLY", quantity="9", unit="PCS"))
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent, require_single_source=True)
    assert result["candidate"]["lines"] == agent["lines"]
    assert not result["questions"]
    assert result["notes"]
    assert (extraction, agent) == before


def test_8899_unpriced_evidence_does_not_hide_only_price_conflict():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    result = compare_readings(extraction, agent)
    assert [(q["code"], q["field"]) for q in result["questions"]] == [
        ("READING_CONFLICT", "lines.0.source_unit_price")
    ]


def test_printed_amount_uniquely_selects_local_price_without_rewriting_reading():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    agent["printed_total_amount"] = "600.00"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["source_unit_price"] == "300"
    assert result["agent_reading"]["lines"][0]["source_unit_price"] == "3"
    assert not result["questions"]


def test_equal_totals_cannot_hide_printed_two_deliveries_merged():
    extraction, agent = fixture()
    agent.update(
        printed_total_quantity="2",
        printed_line_count=2,
        printed_rows=[
            dict(ordinal=1, item_code="SYN-A", quantity="1", due_date="2026-12-03"),
            dict(ordinal=2, item_code="SYN-A", quantity="1", due_date="2026-12-04"),
        ],
    )
    result = compare_readings(extraction, agent)
    structural = [q for q in result["questions"] if q["code"] == "PRINTED_ROW_STRUCTURE"]
    assert len(structural) == 1
    assert structural[0]["field"] == "lines.0.structure"
    assert "原单第 1、2 行的交期分笔" in structural[0]["prompt"]


def test_printed_row_amount_resolves_quantity_and_price_together():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0].update(quantity="20", source_unit_price="0.3")
    agent["printed_rows"] = [dict(ordinal=1, item_code="SYN-A", source_amount="6")]
    result = compare_readings(extraction, agent)
    # Both interpretations multiply to six: neither disputed cell is uniquely known.
    assert {q["field"] for q in result["questions"]} == {
        "lines.0.quantity",
        "lines.0.source_unit_price",
    }


def test_agent_card_suppresses_ocr_noise_but_keeps_required_domain_values():
    extraction, agent = fixture()
    extraction["candidate"]["warnings"] = [dict(code="TABLE_COVERAGE_UNRESOLVED")]
    extraction["candidate"]["lines"] = []
    comparison = compare_readings(extraction, agent)
    order = dict(comparison["candidate"], customer_id="synthetic")
    card = build_chat_card(
        extraction=extraction,
        order=order,
        comparison=comparison,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
    )
    assert not card["questions"]
    assert "6.00" in card["text"] and "本机参考" in card["text"]


def prepare_service(agent, extraction):
    """In-memory draft repository: tests application preparation, never ledger writes."""
    from contextlib import contextmanager
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from uuid import UUID

    from factoryflow.modules.orders.application.chat_orders import ChatOrders

    customer_id = "11111111-1111-4111-8111-111111111111"
    extraction = deepcopy(extraction)
    extraction.update(
        purpose="sales_order",
        extraction_id="22222222-2222-4222-8222-222222222222",
        trace_hash="synthetic",
    )
    records = []
    chat = SimpleNamespace(
        lock=lambda *a: None,
        latest=lambda *a: records[-1] if records else None,
        first_preview=lambda *a: records[0] if records else None,
        get=lambda actor, identifier, *a: next(
            r for r in records if r["prepared_id"] == str(identifier)
        ),
        confirmation=lambda *a: None,
        imported=lambda *a: False,
        matching_customers=lambda *a: [UUID(customer_id)],
        context=lambda *a, **k: ({}, [], {}),
        now=lambda: datetime.now(UTC),
        save=lambda actor, command, identifier, request, result: records.append(deepcopy(result)),
    )
    work = SimpleNamespace(
        chat=chat,
        customers=SimpleNamespace(lock=lambda *a: dict(id=customer_id, full_name="合成客户")),
    )

    @contextmanager
    def transaction():
        yield work

    service = ChatOrders(transaction, lambda *a: deepcopy(extraction))
    actor = SimpleNamespace(user_id=UUID(customer_id), require_write=lambda: None)
    return service, actor, extraction["extraction_id"]


def test_full_lines_draft_recomputes_old_structural_question_and_displays_each_change():
    extraction, agent = fixture()
    agent.update(
        printed_line_count=2,
        printed_total_quantity="2",
        printed_total_amount="6.00",
        printed_rows=[
            dict(ordinal=1, item_code="SYN-A", quantity="1"),
            dict(ordinal=2, item_code="SYN-A", quantity="1"),
        ],
    )
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert not first["ready"]
    revised_lines = [dict(agent["lines"][0], quantity="1"), dict(agent["lines"][0], quantity="1")]
    revised = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=first["prepared_id"],
        changes=dict(lines=revised_lines),
    )
    assert revised["ready"], revised["questions"]
    assert not revised["unresolved_questions"]
    assert revised["text"].startswith("这次改了什么：")
    assert '第 1 行数量："2" → "1"' in revised["text"]
    assert '第 2 行数量：null → "1"' in revised["text"]
    assert revised["dual_read"]["agent_reading"] == agent
    retry = service.prepare(actor, extraction_id=identifier)
    assert retry == revised


def test_full_lines_cannot_dismiss_still_wrong_original_structure():
    extraction, agent = fixture()
    agent.update(printed_line_count=2, printed_total_quantity="2")
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    revised = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=first["prepared_id"],
        changes=dict(lines=deepcopy(agent["lines"])),
    )
    assert not revised["ready"]
    assert any(q["code"] == "PRINTED_ROW_STRUCTURE" for q in revised["questions"])


def test_large_legal_price_has_exact_decimal_total_without_context_overflow():
    extraction, agent = fixture()
    agent["lines"][0]["source_unit_price"] = "9" * 60
    extraction["candidate"] = deepcopy(agent)
    result = compare_readings(extraction, agent)
    order = dict(result["candidate"], customer_id="synthetic")
    card = build_chat_card(
        extraction=extraction,
        order=order,
        comparison=result,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
    )
    assert not card["questions"]
    assert str(2 * int("9" * 60)) + ".00" in card["text"]


def test_line_amount_conflict_is_uniquely_resolved_by_agreed_quantity_and_price():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_amount"] = "6"
    agent["lines"][0]["source_amount"] = "60"
    result = compare_readings(extraction, agent)
    assert not result["questions"]
    assert result["candidate"]["lines"][0]["source_amount"] == "6"
    assert result["agent_reading"]["lines"][0]["source_amount"] == "60"


def test_equivalent_printed_totals_are_not_a_new_question():
    extraction, agent = fixture()
    extraction["candidate"]["printed_total_amount"] = "6.00"
    agent["printed_total_amount"] = "6"
    result = compare_readings(extraction, agent)
    assert not result["questions"]


def test_printed_rows_metadata_and_cell_errors_are_not_structural_conflicts():
    extraction, agent = fixture()
    rows = [dict(ordinal=i + 1, item_code=f"SYN-{i}", quantity="2") for i in range(4)]
    agent["lines"] = [dict(agent["lines"][0], item_code=f"SYN-{i}") for i in range(4)]
    agent.update(printed_rows=deepcopy(rows), printed_total_quantity="8", printed_total_amount="24")
    extraction["candidate"] = deepcopy(agent)
    extraction["candidate"]["printed_rows"] = [
        dict(r, page=1, bounds=[0, 0, 1, 1], source_text="合成 OCR") for r in rows
    ]
    extraction["candidate"]["printed_rows"][0].update(item_code="WRONG", quantity="800")
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    assert not result["questions"]
    assert (extraction, agent) == before


def test_distinct_original_deliveries_require_separate_rows_without_totals():
    extraction, agent = fixture()
    agent["printed_rows"] = [
        dict(item_code="SYN-A", due_date="2026-12-03"),
        dict(item_code="SYN-A", due_date="2026-12-04"),
    ]
    result = compare_readings(extraction, agent)
    assert any(q["code"] == "PRINTED_ROW_STRUCTURE" for q in result["questions"])
    assert "当前第 1 行" in result["questions"][0]["prompt"]


def test_full_array_text_edit_does_not_dismiss_unchanged_price_conflict():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    lines = deepcopy(first["order"]["lines"])
    lines[0]["item_name"] = "合成件更正"
    revised = service.prepare(
        actor, extraction_id=identifier, previous_id=first["prepared_id"], changes=dict(lines=lines)
    )
    assert not revised["ready"]
    assert [(q["code"], q["field"]) for q in revised["questions"]] == [
        ("READING_CONFLICT", "lines.0.source_unit_price")
    ]
    assert service.prepare(actor, extraction_id=identifier) == revised


def test_specific_numeric_edit_keeps_other_cell_uncertainty():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0].update(quantity="20", source_unit_price="300")
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    lines = deepcopy(first["order"]["lines"])
    lines[0]["source_unit_price"] = "4"
    revised = service.prepare(
        actor, extraction_id=identifier, previous_id=first["prepared_id"], changes=dict(lines=lines)
    )
    assert [(q["code"], q["field"]) for q in revised["questions"]] == [
        ("READING_CONFLICT", "lines.0.quantity")
    ]
    assert service.prepare(actor, extraction_id=identifier) == revised


def test_unchanged_full_array_cannot_claim_all_numeric_fields_were_corrected():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    revised = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=first["prepared_id"],
        changes=dict(lines=deepcopy(first["order"]["lines"])),
    )
    assert revised["questions"] == first["questions"]
    assert not revised["ready"]


def test_missing_price_never_presents_source_amount_as_calculated_product():
    from factoryflow.modules.orders.application.printed_evidence import totals

    extraction, agent = fixture()
    agent["lines"][0].update(source_unit_price=None, source_amount="6")
    agent["printed_total_amount"] = "6"
    extraction["candidate"] = deepcopy(agent)
    assert totals(agent["lines"]) == (2, None)
    result = compare_readings(extraction, agent)
    assert not result["questions"]
    rendered = build_chat_card(
        extraction=extraction,
        order=result["candidate"],
        comparison=result,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
    )
    assert "未印价，未能计算" in rendered["text"]


def test_out_of_range_quantity_cannot_be_selected_even_when_printed_total_matches():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["quantity"] = "9999999999999999999999"
    agent["printed_total_quantity"] = "9999999999999999999999"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] == "2"
    assert any(q["field"] == "lines.0.quantity" for q in result["questions"])


def test_explicit_agent_price_choice_survives_later_name_only_full_array_edit():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    chosen = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=first["prepared_id"],
        answers=[
            dict(code="READING_CONFLICT", field="lines.0.source_unit_price", answer="采用 Agent")
        ],
    )
    assert chosen["ready"]
    lines = deepcopy(chosen["order"]["lines"])
    lines[0]["item_name"] = "合成名称更正"
    revised = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=chosen["prepared_id"],
        changes=dict(lines=lines),
    )
    assert revised["ready"], revised["questions"]
    assert service.prepare(actor, extraction_id=identifier) == revised


def test_partial_ocr_ordinal_observations_do_not_claim_an_extra_agent_row():
    extraction, agent = fixture()
    agent["lines"] = [dict(agent["lines"][0], item_code=f"SYN-{i}") for i in range(4)]
    agent.update(
        printed_rows=[dict(ordinal=i + 1) for i in range(4)],
        printed_total_quantity="8",
        printed_total_amount="24",
    )
    extraction["candidate"] = deepcopy(agent)
    extraction["candidate"]["printed_rows"] = [dict(ordinal=i + 1, page=1) for i in range(3)]
    extraction["candidate"]["lines"] = extraction["candidate"]["lines"][:3]
    extraction["candidate"]["lines"][0]["item_name"] = "合成 OCR 错字"
    result = compare_readings(extraction, agent)
    assert len(result["candidate"]["lines"]) == 4
    assert result["notes"]
    assert not result["questions"]


def test_two_uncoded_rows_renamed_keep_unresolved_price_targeted():
    extraction, agent = fixture()
    first_row = dict(agent["lines"][0], item_code=None, item_name="合成甲")
    second_row = dict(first_row, item_name="合成乙")
    agent["lines"] = [first_row, second_row]
    extraction["candidate"]["lines"] = deepcopy(agent["lines"])
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert not first["ready"]
    lines = deepcopy(first["order"]["lines"])
    lines[0]["item_name"], lines[1]["item_name"] = "改名甲", "改名乙"
    revised = service.prepare(
        actor, extraction_id=identifier, previous_id=first["prepared_id"], changes=dict(lines=lines)
    )
    assert not revised["ready"]
    assert {q["field"] for q in revised["questions"]} == {
        "lines.0.source_unit_price",
        "lines.1.source_unit_price",
    }
    assert all("300" in q["prompt"] and "不能唯一定位" in q["prompt"] for q in revised["questions"])


def test_deleted_disputed_row_does_not_leave_generic_old_question():
    extraction, agent = fixture()
    agent["lines"].append(dict(agent["lines"][0], item_code="SYN-B"))
    extraction["candidate"]["lines"] = deepcopy(agent["lines"])
    extraction["candidate"]["lines"][0]["source_unit_price"] = "300"
    service, actor, identifier = prepare_service(agent, extraction)
    first = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    revised = service.prepare(
        actor,
        extraction_id=identifier,
        previous_id=first["prepared_id"],
        changes=dict(lines=[first["order"]["lines"][1]]),
    )
    assert revised["ready"] and not revised["questions"]


def test_internal_review_metadata_is_stripped_only_from_extraction_lines():
    import pytest
    from factoryflow.kernel.contracts import BusinessError
    from factoryflow.modules.orders.application.chat_orders import ChatOrders

    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["review_reasons"] = ["row_amount_mismatch"]
    before = deepcopy(extraction)
    order = ChatOrders._order(extraction, "synthetic", {})
    assert "review_reasons" not in order["lines"][0]
    assert extraction == before
    with pytest.raises(BusinessError, match="INVALID_INPUT"):
        ChatOrders._order(extraction, "synthetic", dict(lines=extraction["candidate"]["lines"]))


def test_customer_name_is_bounded_by_next_labeled_header_in_ocr_row():
    extraction, agent = fixture()
    extraction["pages"] = [
        dict(text="客户名称：合成客户\n订单号：8899", rows=["客户名称：合成客户 订单号：8899"])
    ]
    service, actor, identifier = prepare_service(agent, extraction)
    card = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert card["ready"], card["questions"]
    assert not card["questions"]


def test_english_customer_header_stops_before_order_or_currency_label():
    extraction, agent = fixture()
    extraction["pages"] = [dict(text="Customer Name: 合成客户 Order No.: SYN-1 Currency: CNY")]
    service, actor, identifier = prepare_service(agent, extraction)
    card = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert card["ready"], card["questions"]


def test_real_different_customer_still_blocks_after_trimming_next_header():
    extraction, agent = fixture()
    extraction["candidate"].pop("customer_name")
    extraction["pages"] = [
        dict(
            text="客户名称：另一合成客户 订单号：SYN-1",
            rows=["客户名称：另一合成客户 订单号：SYN-1"],
        )
    ]
    service, actor, identifier = prepare_service(agent, extraction)
    card = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert not card["ready"]
    assert any(q["code"] == "CUSTOMER_IDENTITY_MISMATCH" for q in card["questions"])


def test_missing_quantity_only_asks_the_cell_and_does_not_claim_unprinted_price():
    extraction, agent = fixture()
    agent["lines"][0]["quantity"] = None
    extraction["candidate"] = deepcopy(agent)
    service, actor, identifier = prepare_service(agent, extraction)
    card = service.prepare(actor, extraction_id=identifier, agent_reading=agent)
    assert not card["ready"]
    assert [(q["code"], q["field"]) for q in card["questions"]] == [
        ("QUANTITY_UNCERTAIN", "lines.0.quantity")
    ]
    assert "金额 数量未完整，未能计算" in card["text"]
    assert "未印价" not in card["text"]
    assert "请补充或更正明细" not in card["text"]


def test_local_description_equal_to_agent_structured_identity_is_not_a_note():
    extraction, agent = fixture()
    agent["lines"][0]["specification"] = "合成规格"
    extraction["candidate"]["lines"][0] = dict(
        agent["lines"][0], description="SYN-A 合成件 合成规格"
    )
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    assert not result["notes"]
    assert "lines.0.description" not in result["sources"]
    assert (extraction, agent) == before


def test_genuinely_different_local_description_remains_visible_and_raw():
    extraction, agent = fixture()
    extraction["candidate"]["lines"][0]["description"] = "SYN-A 另一种合成件"
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    assert any("另一种合成件" in note for note in result["notes"])
    assert (extraction, agent) == before


def test_unmatched_local_rows_show_actual_values_without_adding_agent_rows():
    extraction, agent = fixture()
    extra = dict(item_code="SYN-LOCAL", item_name="合成本机独有件", quantity="9", unit="件")
    extraction["candidate"]["lines"].append(extra)
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    note = next(note for note in result["notes"] if "本机第 2 行" in note)
    assert "SYN-LOCAL" in note and "合成本机独有件" in note and '数量 "9"' in note
    assert result["candidate"]["lines"] == agent["lines"]
    assert not result["questions"]
    assert (extraction, agent) == before
