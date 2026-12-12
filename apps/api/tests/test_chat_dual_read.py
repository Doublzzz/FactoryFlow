"""Synthetic dual-reading behavior and backward-compatible cards."""

from copy import deepcopy

import pytest
from factoryflow.modules.orders.application.chat_card import build_chat_card
from factoryflow.modules.orders.application.dual_read import compare_readings


def example():
    line = {
        "item_code": "SYN-A",
        "item_name": "合成件",
        "quantity": "12.500",
        "unit": "KG",
        "source_unit_price": "3.2000",
        "source_amount": None,
    }
    local = {
        "order_number": "SYN-001",
        "business_date": "2026-11-19",
        "currency": "CNY",
        "lines": [line],
        "warnings": [],
        "extra": "keep",
    }
    extraction = {
        "status": "ready",
        "source_id": "synthetic-source",
        "candidate": local,
        "pages": [{"text": "订单日期：2026-11-19"}],
    }
    agent = deepcopy(local)
    agent.pop("extra")
    agent.pop("warnings")
    agent["customer_name"] = "合成客户"
    return extraction, agent


@pytest.mark.parametrize("separator", ["一", "－", "—", "–", "-", " \t一 \u3000", " - "])
def test_item_code_dash_equivalence_aligns_reordered_rows_and_preserves_evidence(separator):
    extraction, agent = example()
    extraction["candidate"]["customer_name"] = agent["customer_name"]
    extraction["candidate"]["lines"] = [
        {
            "item_code": f"A{separator}201",
            "description": f"A{separator}201 合成件",
            "item_name": "合成件",
            "quantity": "12",
            "unit": "PCS",
        },
        {"item_code": "B-202", "item_name": "合成件", "quantity": "12", "unit": "PCS"},
    ]
    agent["lines"] = [
        deepcopy(extraction["candidate"]["lines"][1]),
        {
            "item_code": "A-201",
            "description": "A-201 合成件",
            "item_name": "合成件",
            "quantity": "12",
            "unit": "PCS",
        },
    ]
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent, require_single_source=True)
    assert not result["questions"]
    assert [row["item_code"] for row in result["candidate"]["lines"]] == ["B-202", "A-201"]
    assert result["local_reading"] == before[0]["candidate"]
    assert result["agent_reading"] == before[1]
    assert (extraction, agent) == before


@pytest.mark.parametrize(
    "left,right",
    [
        ("中一A", "中-A"),
        ("A一中", "A-中"),
        ("一A", "-A"),
        ("A—", "A-"),
        ("a-201", "A-201"),
        ("A B", "AB"),
        ("A\n-201", "A-201"),
        ("A\u2028-201", "A-201"),
        ("A\v-201", "A-201"),
        ("A_-201", "A-201"),
    ],
)
def test_item_code_dash_rule_preserves_boundaries(left, right):
    extraction, agent = example()
    extraction["candidate"]["lines"][0]["item_code"] = left
    agent["lines"][0]["item_code"] = right
    result = compare_readings(extraction, agent)
    assert "lines.0.item_code" in result["conflicts"]


@pytest.mark.parametrize("field", ["item_name", "specification", "description", "source_amount"])
def test_item_code_dash_rule_does_not_normalize_other_fields(field):
    extraction, agent = example()
    extraction["candidate"]["lines"][0][field] = "A一201"
    agent["lines"][0][field] = "A-201"
    result = compare_readings(extraction, agent)
    assert f"lines.0.{field}" in result["conflicts"]


@pytest.mark.parametrize("agent_code", [None, "A一201", "DIFFERENT"])
def test_unilateral_identical_or_conflicting_spelling_stays_raw_without_history(agent_code):
    extraction, agent = example()
    extraction["candidate"]["lines"][0]["item_code"] = "A一201"
    agent["lines"][0]["item_code"] = agent_code
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"][0]["item_code"] == agent_code


def card(extraction, comparison):
    order = deepcopy(comparison["candidate"])
    order["customer_id"] = "synthetic-customer"
    return build_chat_card(
        extraction=extraction,
        order=order,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
        comparison=comparison,
    )


def test_raw_evidence_equivalence_and_no_input_mutation():
    extraction, agent = example()
    agent["lines"][0].update(quantity="12.5", unit="公斤", source_unit_price="3.2")
    before = deepcopy((extraction, agent))
    result = compare_readings(extraction, agent)
    assert result["questions"] == []
    assert result["conflicts"] == {}
    assert result["sources"] == {"customer_name": "agent"}
    assert result["candidate"]["extra"] == "keep"
    assert result["local_reading"] == extraction["candidate"]
    assert result["agent_reading"] == agent
    assert result["candidate"]["lines"][0]["quantity"] == "12.5"
    assert (extraction, agent) == before


def test_per_field_conflict_preserves_both_values_and_card_once():
    extraction, agent = example()
    agent["lines"][0]["quantity"] = "13"
    result = compare_readings(extraction, agent)
    assert result["conflicts"] == {"lines.0.quantity": {"local": "12.500", "agent": "13"}}
    questions = [
        q for q in card(extraction, result)["questions"] if q["code"] == "READING_CONFLICT"
    ]
    assert len(questions) == 1
    assert "12.500" in questions[0]["prompt"] and "13" in questions[0]["prompt"]
    assert all(set(q) == {"code", "field", "prompt"} for q in questions)


def test_single_source_visible_and_configurable_but_empty_optional_price_not_blocking():
    extraction, agent = example()
    agent.pop("business_date")
    extraction["candidate"]["lines"][0]["source_unit_price"] = None
    agent["lines"][0]["source_unit_price"] = ""
    result = compare_readings(extraction, agent)
    assert result["sources"]["business_date"] == "local"
    assert result["questions"] == []
    assert '订单日期："2026-11-19"（仅本机读到）' in card(extraction, result)["text"]
    assert '客户："合成客户"（仅 Agent 读到）' in card(extraction, result)["text"]
    strict = compare_readings(extraction, agent, require_single_source=True)
    assert strict["questions"] == []
    assert strict["sources"] == result["sources"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", "12,5"),
        ("quantity", 12.5),
        ("source_unit_price", "NaN"),
        ("source_unit_price", 3.2),
    ],
)
def test_equal_invalid_numbers_are_never_cross_checked(field, value):
    extraction, agent = example()
    extraction["candidate"]["lines"][0][field] = value
    agent["lines"][0][field] = value
    result = compare_readings(extraction, agent)
    assert result["questions"]
    assert card(extraction, result)["questions"]


def test_missing_middle_line_matches_identity_and_keeps_extra_line():
    extraction, agent = example()
    a = deepcopy(agent["lines"][0])
    b = dict(a, item_code="SYN-B", quantity="20")
    c = dict(a, item_code="SYN-C", quantity="30")
    extraction["candidate"]["lines"] = [a, b, c]
    agent["lines"] = [deepcopy(a), deepcopy(c)]
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"] == agent["lines"]
    assert not result["questions"]
    assert any("本机 3 行" in note for note in result["notes"])


def test_extra_agent_line_is_not_lost_and_reorder_is_aligned():
    extraction, agent = example()
    a = deepcopy(agent["lines"][0])
    b = dict(a, item_code="SYN-B", quantity="20")
    extraction["candidate"]["lines"] = [a, b]
    agent["lines"] = [deepcopy(b), deepcopy(a), dict(a, item_code="SYN-C")]
    result = compare_readings(extraction, agent)
    assert [line["item_code"] for line in result["candidate"]["lines"]] == [
        "SYN-B",
        "SYN-A",
        "SYN-C",
    ]
    assert result["conflicts"] == {}
    assert result["sources"]["lines.2.item_code"] == "agent"


def test_free_description_equals_structured_identity_without_redundant_questions():
    extraction, agent = example()
    extraction["candidate"]["lines"][0] = {
        "description": "SYN-A 合成件",
        "quantity": "12.500",
        "unit": "KG",
    }
    agent["lines"][0]["source_unit_price"] = None
    result = compare_readings(extraction, agent, require_single_source=True)
    assert not [q for q in result["questions"] if q["field"].startswith("lines.")]
    assert not result["conflicts"]


def test_item_codes_are_not_fuzzily_rewritten():
    extraction, agent = example()
    agent["lines"][0]["item_code"] = "SYNA"
    result = compare_readings(extraction, agent)
    assert result["conflicts"]["lines.0.item_code"] == {"local": "SYN-A", "agent": "SYNA"}


def test_cross_checked_numbers_remove_generic_ocr_question_only():
    extraction, agent = example()
    extraction["pages"][0]["text"] += "\n合成件 12 ． 5"
    result = compare_readings(extraction, agent)
    assert "OCR_NUMERIC_UNCERTAIN" not in {q["code"] for q in card(extraction, result)["questions"]}
    extraction["candidate"]["warnings"] = [{"code": "TABLE_COVERAGE_UNRESOLVED"}]
    result = compare_readings(extraction, agent)
    assert "SOURCE_COVERAGE" not in {q["code"] for q in card(extraction, result)["questions"]}


def test_comparison_none_preserves_legacy_card_bytes():
    extraction, agent = example()
    kwargs = dict(
        extraction=extraction,
        order=agent,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
    )
    assert build_chat_card(**kwargs) == build_chat_card(**kwargs, comparison=None)


def test_disagreeing_free_and_structured_names_create_one_identity_conflict():
    extraction, agent = example()
    extraction["candidate"]["lines"][0] = {
        "description": "合成旧名称",
        "quantity": "12.500",
        "unit": "KG",
    }
    agent["lines"][0]["source_unit_price"] = None
    result = compare_readings(extraction, agent, require_single_source=True)
    issues = [q for q in result["questions"] if q["field"].startswith("lines.")]
    assert issues == []
    assert result["candidate"]["lines"] == agent["lines"]
    assert any("合成旧名称" in note for note in result["notes"])


def test_source_amount_is_visible_and_invalid_amount_blocks():
    extraction, agent = example()
    extraction["candidate"]["lines"][0]["source_amount"] = "40.00"
    result = compare_readings(extraction, agent)
    assert '金额本机读 "40.00"' in card(extraction, result)["text"]
    assert result["candidate"]["lines"][0].get("source_amount") is None
    extraction["candidate"]["lines"][0]["source_amount"] = "NaN"
    agent["lines"][0]["source_amount"] = "NaN"
    result = compare_readings(extraction, agent)
    assert any(q["field"] == "lines.0.source_amount" for q in result["questions"])


def test_explicit_total_resolves_only_redundant_cell_coverage_warning():
    extraction, agent = example()
    extraction["candidate"]["warnings"] = [{"code": "TABLE_COVERAGE_UNRESOLVED", "page": 1}]
    extraction["pages"][0]["text"] += "\n明细行数：1"
    result = compare_readings(extraction, agent)
    assert "SOURCE_COVERAGE" not in {q["code"] for q in card(extraction, result)["questions"]}
    extraction["pages"][0]["text"] = "明细行数：2"
    updated = compare_readings(extraction, agent)
    assert "PRINTED_ROW_STRUCTURE" in {q["code"] for q in card(extraction, updated)["questions"]}
    extraction["pages"][0]["text"] = "明细行数：1"
    extraction["warnings"] = [{"code": "MISSING_PAGE"}]
    assert "SOURCE_COVERAGE" not in {q["code"] for q in card(extraction, result)["questions"]}


def test_unrelated_equal_count_rows_are_not_arbitrarily_paired():
    extraction, agent = example()
    extraction["candidate"]["lines"] = [
        {"description": "本机甲", "quantity": "1", "unit": "PCS"},
        {"description": "本机乙", "quantity": "2", "unit": "PCS"},
    ]
    agent["lines"] = [
        {"item_name": "Agent 丙", "quantity": "3", "unit": "PCS"},
        {"item_name": "Agent 丁", "quantity": "4", "unit": "PCS"},
    ]
    result = compare_readings(extraction, agent)
    assert result["candidate"]["lines"] == agent["lines"]
    assert not result["questions"]


def test_calendar_dates_and_currency_aliases_are_equal_without_losing_raw():
    extraction, agent = example()
    agent.update(business_date="2026年11月19日", due_date="2026年12月8日", currency="人民币")
    extraction["candidate"]["due_date"] = "2026-12-08"
    result = compare_readings(extraction, agent)
    assert result["questions"] == []
    assert result["agent_reading"]["business_date"] == "2026年11月19日"
    assert result["candidate"]["business_date"] == "2026-11-19"
    assert result["candidate"]["due_date"] == "2026-12-08"
    assert result["candidate"]["currency"] == "CNY"
    assert card(extraction, result)["questions"] == []


def test_single_agent_calendar_date_is_canonical_only_in_candidate():
    extraction, agent = example()
    extraction["candidate"].pop("business_date")
    agent["business_date"] = "2026年11月19日"
    result = compare_readings(extraction, agent)
    assert result["candidate"]["business_date"] == "2026-11-19"
    assert result["sources"]["business_date"] == "agent"
    assert result["agent_reading"]["business_date"] == "2026年11月19日"


def test_blank_local_quantity_filled_by_agent_is_single_source_not_invalid():
    extraction, agent = example()
    extraction["candidate"]["lines"][0]["quantity"] = ""
    result = compare_readings(extraction, agent)
    assert result["sources"]["lines.0.quantity"] == "agent"
    assert result["candidate"]["lines"][0]["quantity"] == "12.500"
    assert card(extraction, result)["questions"] == []


def test_identical_repeated_lines_are_preserved_once_per_observation():
    extraction, agent = example()
    extraction["candidate"]["lines"] *= 2
    agent["lines"] *= 2
    result = compare_readings(extraction, agent)
    assert len(result["candidate"]["lines"]) == 2
    assert result["questions"] == []


def test_conflict_prompts_use_business_titles_and_internal_fields_stay_paths():
    extraction, agent = example()
    agent["lines"][0]["source_unit_price"] = "235"
    result = compare_readings(extraction, agent)
    question = result["questions"][0]
    assert question["field"] == "lines.0.source_unit_price"
    assert "第 1 行单价" in question["prompt"]
    assert "lines." not in question["prompt"]


def spaced_table_example():
    extraction, agent = example()
    names = ("合成甲", "合成乙", "合成丙")
    local_prices = (None, "462", None)
    read_prices = ("1.75", "4.62", "0.35")
    raw_prices = ("1 · 75", "462", "0 · 35")
    local_lines, agent_lines, rows = [], [], []
    for i, name in enumerate(names):
        line = dict(
            item_code=f"SYN-{i}",
            item_name=name,
            description=f"SYN-{i} {name}",
            quantity=str(10 + i),
            unit="PCS",
            source_unit_price=local_prices[i],
        )
        local_lines.append(line)
        agent_lines.append(dict(line, description=None, source_unit_price=read_prices[i]))
        rows.append(f"{i + 1} SYN-{i} {name} {10 + i} PCS {raw_prices[i]}")
    rows.append("明 细 行 数 ： 3 第 1 页 / 共 1 页")
    extraction["candidate"].update(
        lines=local_lines, warnings=[{"code": "TABLE_COVERAGE_UNRESOLVED", "page": 1}]
    )
    extraction["pages"] = [{"number": 1, "text": "\n".join(rows), "rows": rows}]
    agent["lines"] = agent_lines
    return extraction, agent


def test_spaced_footer_and_located_ambiguities_leave_only_real_field_conflict():
    extraction, agent = spaced_table_example()
    result = compare_readings(extraction, agent)
    rendered = card(extraction, result)
    assert {q["code"] for q in rendered["questions"]} == {"READING_CONFLICT"}
    assert result["sources"]["lines.0.source_unit_price"] == "agent"
    assert '描述："SYN-0 合成甲"（仅本机读到）' not in rendered["text"]
    assert "源金额：未填" not in rendered["text"]


@pytest.mark.parametrize("extra", ["备注：包装重量 2 · 75", "SYN-0 合成甲 10 PCS 9 · 25"])
def test_unlocated_or_unexplained_raw_ambiguity_still_blocks(extra):
    extraction, agent = spaced_table_example()
    extraction["pages"][0]["text"] += "\n" + extra
    extraction["pages"][0]["rows"].append(extra)
    result = compare_readings(extraction, agent)
    assert {q["code"] for q in card(extraction, result)["questions"]} == {"READING_CONFLICT"}


def test_explicit_missing_page_survives_equal_line_totals_and_readings():
    extraction, agent = spaced_table_example()
    extraction["pages"][0]["text"] = extraction["pages"][0]["text"].replace("共 1 页", "共 2 页")
    result = compare_readings(extraction, agent)
    assert "SOURCE_COVERAGE" not in {q["code"] for q in card(extraction, result)["questions"]}


def test_agent_due_date_does_not_hide_two_explicit_original_due_dates():
    extraction, agent = example()
    extraction["pages"][0]["text"] += "\n交期：2026-12-01\n交期：2026-12-02"
    agent["due_date"] = "2026-12-01"
    result = compare_readings(extraction, agent)
    assert "DUE_DATE_UNCERTAIN" not in {q["code"] for q in card(extraction, result)["questions"]}
    assert result["candidate"]["due_date"] == "2026-12-01"


def test_column_ordered_text_and_spaced_names_without_unit_cells_are_located():
    extraction, agent = spaced_table_example()
    rows = extraction["pages"][0]["rows"]
    rows[:-1] = [
        row.replace("合成甲", "合 成 甲")
        .replace("合成乙", "合 成 乙")
        .replace("合成丙", "合 成 丙")
        .replace(" PCS", "")
        for row in rows[:-1]
    ]
    extraction["pages"][0]["text"] = (
        "明 细 行 数 ： 3 品 名 合 成 甲 合 成 乙 合 成 丙 数 量 10 11 12 "
        "单 价 1 · 75 462 0 · 35 第 1 页 / 共 1 页"
    )
    result = compare_readings(extraction, agent)
    assert {q["code"] for q in card(extraction, result)["questions"]} == {"READING_CONFLICT"}


def test_explicit_missing_page_blocks_even_without_parser_warning():
    extraction, agent = spaced_table_example()
    extraction["candidate"]["warnings"] = []
    extraction["pages"][0]["text"] = extraction["pages"][0]["text"].replace("共 1 页", "共 2 页")
    result = compare_readings(extraction, agent)
    assert "SOURCE_COVERAGE" not in {q["code"] for q in card(extraction, result)["questions"]}


def test_human_changed_single_source_value_does_not_inherit_original_source_tag():
    extraction, agent = example()
    agent.pop("business_date")
    result = compare_readings(extraction, agent)
    order = deepcopy(result["candidate"])
    order.update(customer_id="synthetic-customer", business_date="2026-11-20")
    rendered = build_chat_card(
        extraction=extraction,
        order=order,
        customer_name="合成客户",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
        comparison=result,
    )
    assert '订单日期："2026-11-20"（仅本机读到）' not in rendered["text"]
    assert '订单日期："2026-11-20"' in rendered["text"]
