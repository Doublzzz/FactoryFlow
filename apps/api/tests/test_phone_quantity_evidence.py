from copy import deepcopy

import pytest
from factoryflow.modules.orders.application.chat_card import build_chat_card
from factoryflow.modules.orders.application.chat_orders import ChatOrders
from factoryflow.modules.orders.application.dual_read import compare_readings
from factoryflow.modules.orders.domain.order import prepare_order


def readings(q="700", amount="220.50"):
    local = {
        "lines": [{"item_code": "SYN-A", "quantity": q, "unit": "件", "source_unit_price": "0.315"}]
    }
    agent = deepcopy(local)
    agent["lines"][0].update(quantity=None, unit=None)
    agent["printed_rows"] = [{"ordinal": 1, "item_code": "SYN-A", "source_amount": amount}]
    return {"candidate": local}, agent


def card(result, order=None):
    return build_chat_card(
        extraction={"candidate": result["local_reading"]},
        order=result["candidate"] if order is None else order,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
        comparison=result,
    )


def test_adopt_only_observed_quantity_with_printed_row_amount():
    extraction, agent = readings()
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] == "700"
    assert result["candidate"]["lines"][0]["unit"] == "件"
    assert result["notes"]
    assert (extraction, agent) == before
    assert result["agent_reading"]["lines"][0]["quantity"] is None


def test_bad_local_quantity_stays_missing_with_integer_hint():
    extraction, agent = readings("006", "283.50")
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] is None
    rendered = card(result)
    questions = [q for q in rendered["questions"] if q["field"] == "lines.0.quantity"]
    assert len(questions) == 1
    assert (
        questions[0]["prompt"]
        == "第 1 行数量没读清，单上行金额 283.50、单价 0.315，对应 900 件，对吗？"
    )
    assert '单位："件"（仅本机读到）' in rendered["text"]
    assert result["candidate"]["lines"][0]["unit"] is None


def test_no_printed_evidence_does_not_adopt_local_quantity_or_unit():
    extraction, agent = readings()
    del agent["printed_rows"]
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] is None
    assert result["candidate"]["lines"][0]["unit"] is None
    assert '单位："件"（仅本机读到）' in card(result)["text"]


def test_wrong_printed_row_identity_cannot_promote_quantity():
    extraction, agent = readings()
    agent["printed_rows"][0]["item_code"] = "OTHER"
    assert compare_readings(extraction, agent)["candidate"]["lines"][0]["quantity"] is None


def test_price_conflict_remains_separate():
    extraction, agent = readings()
    agent["lines"][0]["quantity"] = "700"
    agent["lines"][0]["source_unit_price"] = "2.35"
    extraction["candidate"]["lines"][0]["source_unit_price"] = "235"
    del agent["printed_rows"]
    result = compare_readings(extraction, agent)
    assert any(q["field"] == "lines.0.source_unit_price" for q in result["questions"])


def test_known_quantity_missing_unit_can_use_printed_amount():
    extraction, agent = readings()
    agent["lines"][0]["quantity"] = "700"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["unit"] == "件"
    assert any("单位" in note and "本机" in note for note in result["notes"])


@pytest.mark.parametrize("reason", ["zero", "amount_conflict", "handwritten", "ambiguous"])
def test_unsafe_evidence_does_not_promote(reason):
    extraction, agent = readings()
    if reason == "zero":
        extraction["candidate"]["lines"][0]["source_unit_price"] = "0"
        agent["lines"][0]["source_unit_price"] = "0"
        agent["printed_rows"][0]["source_amount"] = "0"
    elif reason == "amount_conflict":
        extraction["candidate"]["lines"][0]["source_amount"] = "999"
    elif reason == "handwritten":
        extraction["candidate"]["lines"][0]["review_reasons"] = ["HANDWRITTEN_CORRECTION"]
    else:
        extraction["candidate"]["lines"] *= 2
        agent["lines"] *= 2
    result = compare_readings(extraction, agent)
    assert not result["candidate"]["lines"][0]["quantity"]
    assert not result["candidate"]["lines"][0]["unit"]


def test_unit_completion_preserves_agent_quantity_literal():
    extraction, agent = readings("700", "220.50")
    agent["lines"][0]["quantity"] = "700.0"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] == "700.0"
    assert result["candidate"]["lines"][0]["unit"] == "件"


def test_unique_name_and_spec_without_code_uses_explicit_printed_ordinal():
    extraction, agent = readings()
    for row in (extraction["candidate"]["lines"][0], agent["lines"][0]):
        row.pop("item_code")
        row.update(item_name="合成片", specification="10mm")
    agent["printed_rows"][0].pop("item_code")
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["quantity"] == "700"
    assert result["candidate"]["lines"][0]["unit"] == "件"


def test_conflicting_amount_disables_integer_hint():
    extraction, agent = readings("006", "283.50")
    extraction["candidate"]["lines"][0]["source_amount"] = "999"
    questions = card(compare_readings(extraction, agent))["questions"]
    assert all("对应 900" not in q["prompt"] for q in questions)


@pytest.mark.parametrize(
    "edit", [{"item_code": "SYN-OTHER"}, {"source_unit_price": "1.25"}, {"source_amount": "88.88"}]
)
def test_changed_draft_cannot_inherit_an_unrelated_quantity_hint(edit):
    extraction, agent = readings("006", "283.50")
    comparison = compare_readings(extraction, agent)
    order = deepcopy(comparison["candidate"])
    order["lines"][0].update(edit)
    revised = card(comparison, order)
    assert all("对应 900" not in q["prompt"] for q in revised["questions"])
    if "item_code" in edit:
        assert '单位："件"（仅本机读到）' not in revised["text"]


def test_zero_does_not_replace_unknown_price_or_fill_quantity():
    extraction, agent = readings()
    extraction["candidate"]["lines"][0]["source_unit_price"] = None
    agent["lines"][0]["source_unit_price"] = None
    agent["printed_rows"][0]["source_amount"] = "0"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["source_unit_price"] is None
    assert result["candidate"]["lines"][0]["quantity"] is None


def test_missing_printed_amount_observation_is_not_conflicting_amount():
    extraction, agent = readings()
    extraction["candidate"]["printed_rows"] = deepcopy(agent["printed_rows"])
    agent["printed_rows"][0].pop("source_amount")
    assert compare_readings(extraction, agent)["candidate"]["lines"][0]["quantity"] == "700"


def test_optional_blank_amounts_in_a_reading_are_absent_in_the_order_proposal():
    extraction, agent = readings()
    agent["lines"][0]["source_amount"] = ""
    comparison = compare_readings(extraction, agent)
    candidate = comparison["candidate"]
    candidate.update(order_number="SYN-OPTIONAL-01", business_date="2026-12-02", currency="CNY")
    candidate["lines"].append({"item_code": "SYN-B", "quantity": "1", "source_unit_price": "  "})
    order = ChatOrders._order(
        {"candidate": candidate}, "00000000-0000-4000-8000-000000000001", {}, comparison_draft=True
    )
    assert order["lines"][0]["source_amount"] is None
    assert order["lines"][1]["source_unit_price"] is None
    assert comparison["agent_reading"]["lines"][0]["source_amount"] == ""
    assert prepare_order(order).lines[0].quantity.canonical == "700"
