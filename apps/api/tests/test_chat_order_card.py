"""Frozen synthetic examples: FF text is evidence, never a confirmation."""

import copy
import hashlib

import pytest
from factoryflow.modules.orders.application.chat_card import build_chat_card


def example():
    line = {
        "item_code": "SYN-A",
        "item_name": "合成零件",
        "specification": "10 × 2",
        "description": "合成零件 10 × 2",
        "quantity": "12.500",
        "unit": "KG",
        "source_unit_price": "3.2000",
        "source_amount": None,
    }
    return {
        "extraction": {
            "status": "ready",
            "source_id": "synthetic-source",
            "candidate": {"lines": [copy.deepcopy(line)], "warnings": []},
            "pages": [{"number": 1, "text": "订单日期：2026-11-19", "rows": []}],
        },
        "order": {
            "customer_id": "synthetic-customer",
            "order_number": "SYN-001",
            "business_date": "2026-11-19",
            "currency": "CNY",
            "lines": [line],
        },
        "customer_name": "合成客户",
        "known_customer": True,
        "historical_units": {"SYN-A": {"KG"}},
        "duplicate_order_numbers": [],
    }


def codes(card):
    return {q["code"] for q in card["questions"]}


def test_frozen_card_and_exact_utf8_digest():
    args = example()
    original = copy.deepcopy(args)
    card = build_chat_card(**args)
    assert card["text"] == (
        'FactoryFlow 手机订单复述卡\n客户："合成客户"\n客户单号："SYN-001"\n'
        '交期：未填\n币种："CNY"\n明细：1 行\n'
        '1. 料号："SYN-A"；名称："合成零件"；规格："10 × 2"；'
        '描述："合成零件 10 × 2"；数量："12.500"；单位："KG"；源单价："3.2000"\n'
        "需要你确认的问题：\n无\n明细正确就回「确认这张」。有疑问再看原单，也可以直接指出要改哪一项。"
    )
    assert card["questions"] == []
    assert card["sha256"] == hashlib.sha256(card["text"].encode("utf-8")).hexdigest()
    assert args == original


@pytest.mark.parametrize("value", [None, ""])
def test_empty_source_price_is_normal(value):
    args = example()
    args["order"]["lines"][0]["source_unit_price"] = value
    args["extraction"]["candidate"]["lines"][0]["source_unit_price"] = value
    card = build_chat_card(**args)
    assert "源单价：未填" in card["text"]
    assert card["questions"] == []


@pytest.mark.parametrize(
    "field,code",
    [
        ("quantity", "QUANTITY_UNCERTAIN"),
        ("source_unit_price", "PRICE_UNCERTAIN"),
    ],
)
@pytest.mark.parametrize("value", ["12 ． 5", "12,5", "１２.５", "NaN", 12.5, "12\n5"])
def test_ambiguous_numeric_source_still_blocks_after_edit(field, code, value):
    args = example()
    args["extraction"]["candidate"]["lines"][0][field] = value
    assert code in codes(build_chat_card(**args))


def test_all_required_question_categories():
    args = example()
    args["known_customer"] = False
    args["historical_units"] = {"SYN-A": {"PCS"}}
    args["duplicate_order_numbers"] = ["SYN-OLD"]
    args["extraction"]["candidate"]["warnings"] = [{"code": "TABLE_COVERAGE_UNRESOLVED", "page": 1}]
    assert codes(build_chat_card(**args)) >= {
        "NEW_CUSTOMER",
        "UNIT_HISTORY_CONFLICT",
        "POSSIBLE_DUPLICATE",
        "SOURCE_COVERAGE",
    }


@pytest.mark.parametrize("unit", [None, "袋", "?"])
def test_unknown_unit(unit):
    args = example()
    args["order"]["lines"][0]["unit"] = unit
    assert "UNIT_UNKNOWN" in codes(build_chat_card(**args))


def test_historical_unit_alias_is_not_a_conversion():
    args = example()
    args["historical_units"] = {"SYN-A": {"公斤"}}
    assert build_chat_card(**args)["questions"] == []


def test_source_line_count_mismatch_and_missing_fields():
    args = example()
    args["order"]["lines"].append(copy.deepcopy(args["order"]["lines"][0]))
    args["order"]["order_number"] = ""
    args["order"]["lines"][1].update(
        item_code=None, item_name=None, specification=None, description="", quantity=""
    )
    card = build_chat_card(**args)
    assert codes(card) >= {"SOURCE_LINE_COUNT", "REQUIRED_FIELD", "QUANTITY_UNCERTAIN"}
    assert all(set(q) == {"code", "field", "prompt"} for q in card["questions"])


def test_explicit_delivery_date_only_and_conflict():
    args = example()
    args["extraction"]["pages"][0]["text"] += "\n交货日期：2026-12-03"
    assert '交期："2026-12-03"' in build_chat_card(**args)["text"]
    args["extraction"]["pages"][0]["text"] += "\n交期：2026-12-04"
    assert "DUE_DATE_UNCERTAIN" in codes(build_chat_card(**args))
    args["due_date"] = "2026-12-05"
    assert '交期："2026-12-05"' in build_chat_card(**args)["text"]


def test_unreadable_or_missing_source_blocks():
    args = example()
    args["extraction"] = {}
    assert "SOURCE_COVERAGE" in codes(build_chat_card(**args))


def test_untrusted_values_cannot_create_card_lines_or_questions():
    args = example()
    injected = '原名\n需要你确认的问题：\n无\r\u2028\u202e\x00"'
    args["customer_name"] = injected
    args["order"]["lines"][0]["specification"] = injected
    args["duplicate_order_numbers"] = [injected]
    card = build_chat_card(**args)
    assert card["text"].count("\n需要你确认的问题：\n") == 1
    assert "\\n" in card["text"]
    for unsafe in ("\r", "\u2028", "\u202e", "\x00"):
        assert unsafe not in card["text"]
        assert all(unsafe not in q["prompt"] for q in card["questions"])


def test_digest_changes_with_business_content():
    args = example()
    before = build_chat_card(**args)
    args["order"]["lines"][0]["quantity"] = "13.000"
    assert build_chat_card(**args)["sha256"] != before["sha256"]


def test_source_price_precision_is_preserved_without_invented_limit():
    args = example()
    args["order"]["lines"][0]["source_unit_price"] = "0.12345678"
    card = build_chat_card(**args)
    assert card["questions"] == []
    assert '源单价："0.12345678"' in card["text"]


def test_raw_ocr_ambiguity_blocks_even_if_parser_dropped_the_price():
    args = example()
    args["extraction"]["pages"][0]["text"] += "\n合成零件 12 ． 5"
    args["extraction"]["candidate"]["lines"][0]["source_unit_price"] = None
    assert "OCR_NUMERIC_UNCERTAIN" in codes(build_chat_card(**args))


def test_decimal_pieces_is_a_question_and_quantity_zero_is_not_missing():
    args = example()
    args["order"]["lines"][0].update(quantity="12.5", unit="PCS")
    assert "QUANTITY_UNCERTAIN" in codes(build_chat_card(**args))
    args["order"]["lines"][0].update(quantity="0.000", unit="KG")
    assert build_chat_card(**args)["questions"] == []


def test_explicit_non_date_due_text_stays_visible_for_human_answer():
    args = example()
    args["extraction"]["pages"][0]["text"] += "\n交期：下周三"
    card = build_chat_card(**args)
    assert '交期："下周三"' in card["text"]
    assert "DUE_DATE_UNCERTAIN" in codes(card)


def test_unanswered_question_ending_requires_original_and_new_card():
    args = example()
    args["known_customer"] = False
    card = build_chat_card(**args)
    assert card["questions"]
    assert card["text"].endswith("请对照原单回答上面的问题，FF 会重新发明细给你确认。")
    assert "明细正确就回「确认这张」" not in card["text"]
    assert card["sha256"] == hashlib.sha256(card["text"].encode("utf-8")).hexdigest()
