"""Original synthetic counterexamples, independent of the ten known order answers."""

from copy import deepcopy

import pytest
from factoryflow.modules.documents.domain.candidate import propose
from test_ordinal_document_candidate import page


@pytest.mark.parametrize("prefix", ["备注：", "说明：", "Notes: ", "条款：", "预计", "客户说"])
def test_quoted_or_estimated_totals_are_not_printed_summary(prefix):
    c = propose([prefix + "合计数量 37件 CNY 91.25"])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


@pytest.mark.parametrize(
    "suffix", ["付款 90元", "优惠 5元", "折扣 8元", "税额 4元", "应付 72元", "payment CNY 99"]
)
def test_adjustments_do_not_supply_missing_printed_order_amount(suffix):
    c = propose(["合计数量 37件 " + suffix])
    assert c["printed_total_quantity"] == "37"
    assert "printed_total_amount" not in c
    c = propose(["合计数量 37件 合计金额 91.25 " + suffix])
    assert c["printed_total_amount"] == "91.25"


def test_multiple_totals_on_same_ocr_line_remain_ambiguous():
    c = propose(["合计数量 37件 CNY 91.25 合计数量 38件 CNY 93.00"])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


@pytest.mark.parametrize("number", ["1,23", "9.8.7", "-10", "- 10", "+ 10", "1,234,56"])
def test_malformed_or_signed_printings_cannot_be_partially_read_as_valid_totals(number):
    c = propose([f"合计数量 {number}件 CNY {number}"])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


def test_stacked_code_left_of_long_heading_and_stacked_schedule_keep_column_ownership():
    p = page(
        ["项次", "品名／厂商料号", "数量", "单价", "金额", "制令号"],
        [
            (38, ["", "品名规格", "单位", "", "", "交期"]),
            (70, ["", "合成连接片", "17", "", "", ""]),
            (90, ["1", "G-207", "", "2.5", "42.50", "MO-Z7"]),
            (110, ["", "Z1 黑色", "件", "", "", "2027-04-09"]),
            (160, ["合计", "", "17件", "", "42.50", ""]),
        ],
    )
    # Left-aligned code remains to the right of the observed ordinal label gap.
    for w in p["lines"][0]["words"]:
        if w["text"] in ("G-207", "合成连接片", "Z1 黑色"):
            w.update(x=128, width=65)
    c = propose(p["rows"], pages=[p])
    assert c["lines"][0]["item_code"] == "G-207"
    assert c["lines"][0]["specification"] == "Z1 黑色"
    assert c["lines"][0]["source_amount"] == "42.50"
    assert c["lines"][0]["due_date"] == "2027-04-09"
    assert c["printed_rows"][0]["work_order"] == "MO-Z7"


def test_separate_stacked_name_and_code_headers_keep_both_fields():
    p = page(
        ["序号", "品名", "数量", "单价", "金额"],
        [
            (38, ["", "料号", "", "", ""]),
            (70, ["1", "合成垫片", "19", "2", "38.00"]),
            (90, ["", "G-Q9", "", "", ""]),
            (130, ["合计", "", "19件", "", "38.00"]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert c["lines"][0]["item_name"] == "合成垫片"
    assert c["lines"][0]["item_code"] == "G-Q9"


@pytest.mark.parametrize("amount", ["19.70", "267.03", "9876.54"])
def test_amount_column_small_overhang_uses_observed_footer_not_line_sum(amount):
    p = page(
        ["序号", "料号", "品名", "数量", "单价", "金额", "税率"],
        [
            (70, ["1", "G-91", "合成铆钉", "13", "2", "26", "0"]),
            (130, ["合计", "", "", "19", "", amount, ""]),
        ],
    )
    # End of amount bbox overhangs the inferred boundary by 8 pixels (8%).
    word = next(w for w in p["lines"][0]["words"] if w["text"] == amount)
    word.update(x=858, width=90)
    c = propose(p["rows"], pages=[p])
    assert c["printed_total_quantity"] == "19"
    assert c["printed_total_amount"] == amount
    word.update(x=900, width=90)  # substantial overlap into the tax column
    c = propose(p["rows"], pages=[p])
    assert "printed_total_amount" not in c


def test_tax_rate_column_cannot_be_concatenated_to_source_amount():
    p = page(
        ["序号", "料号", "品名", "数量", "单价", "金额", "税率", "交期"],
        [
            (70, ["1", "G-71", "合成端盖", "13", "2", "26.00", "13%", "2027-02-11"]),
            (130, ["合计", "", "", "13", "", "29.38", "", ""]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert c["lines"][0]["source_amount"] == "26.00"
    assert c["lines"][0]["due_date"] == "2027-02-11"
    assert c["printed_total_amount"] == "29.38"


@pytest.mark.parametrize(
    "due,expected",
    [
        ("2027/2/3", "2027-02-03"),
        ("2027年2月4日", "2027-02-04"),
        ("2027-02-30", None),
        ("2/3", None),
        ("尽快", None),
        ("2027-02-03 2027-02-04", None),
    ],
)
def test_candidate_due_dates_require_complete_valid_unambiguous_cell(due, expected):
    p = page(
        ["序号", "料号", "品名", "数量", "交期"],
        [
            (70, ["1", "G-82", "合成片", "17", due]),
            (130, ["2", "G-82", "合成片", "23", "2027-03-12"]),
        ],
    )
    original = deepcopy(p)
    c = propose(p["rows"], pages=[p])
    assert len(c["lines"]) == 2  # same identity is not a reason to merge schedules
    assert c["lines"][0].get("due_date") == expected
    assert c["lines"][1]["due_date"] == "2027-03-12"
    assert c["printed_rows"][0]["due_date"] == due
    assert "printed_total_quantity" not in c
    assert p == original


def test_adjacent_code_label_gap_keeps_left_aligned_code_in_a_sloped_table():
    p = page(
        ["序号", "料号", "品名", "数量", "单价"],
        [
            (72, ["1", "T-A1", "合成线束", "38", "0.05"]),
            (112, ["2", "T-B3", "合成垫片", "40", "1.6"]),
        ],
    )
    words = p["lines"][0]["words"]
    # A short ordinal header and a wide code header leave a visible gutter.
    # The second code is on its right, but just left of the center midpoint.
    words[0].update(width=40)
    words[1].update(x=136, width=162)
    next(w for w in words if w["text"] == "2").update(x=15, width=15)
    next(w for w in words if w["text"] == "T-B3").update(x=97, width=41)
    original = deepcopy(p)
    c = propose(p["rows"], pages=[p])
    assert [row["item_code"] for row in c["lines"]] == ["T-A1", "T-B3"]
    assert [row["ordinal"] for row in c["printed_rows"]] == [1, 2]
    assert c["printed_rows"][1]["item_code"] == "T-B3"
    assert p == original
    # A physical grid must still take precedence over inferred label gaps.
    p["table_grids"] = [{"x_edges": [0, 140, 300, 460, 620, 810], "y_edges": [43, 90, 140]}]
    with_grid = propose(p["rows"], pages=[p])
    assert with_grid["lines"][1]["item_code"] is None


@pytest.mark.parametrize(
    ("labels", "unit"),
    [
        (["数量单位 件"], "件"),
        (["数量单位件"], "件"),
        (["數量單位KG"], "KG"),
        (["数量单位套", "数量单位箱"], ""),
        (["数量单位件 下次改箱"], ""),
        (["数量单位件元"], ""),
        (["數量單位：KG"], "KG"),
        (["数量单位: PCS"], "PCS"),
        (["数量单位：件/套"], ""),
        (["数量单位：KG", "数量单位：件"], ""),
        (["数量单位：KG", "数量单位：待定"], ""),
        (["备注：数量单位 件"], ""),
        (["数量单位：件 下次改箱"], ""),
        (["数量单位：不确定"], ""),
        (["总数量 12 件"], ""),
    ],
)
def test_unambiguous_page_unit_requires_a_standalone_printed_label(labels, unit):
    p = page(
        ["序号", "料号", "品名", "数量", "单价"],
        [(72, ["1", "T-S2", "合成接头", "6", "3"]), (124, ["2", "T-S5", "合成夹具", "2", "5"])],
    )
    for word in p["lines"][0]["words"]:
        word["y"] += 80
    for index, label in enumerate(labels):
        p["lines"][0]["words"].append(
            dict(text=label, x=80 + index * 240, y=45, width=130, height=15)
        )
    c = propose(p["rows"], pages=[p])
    assert [row["unit"] for row in c["lines"]] == [unit, unit]


def test_page_unit_never_overrides_or_fills_a_dedicated_unit_column():
    p = page(
        ["序号", "料号", "品名", "数量", "单位", "单价"],
        [
            (72, ["1", "T-S2", "合成接头", "6", "套", "3"]),
            (124, ["2", "T-S5", "合成夹具", "2", "", "5"]),
        ],
    )
    for word in p["lines"][0]["words"]:
        word["y"] += 80
    p["lines"][0]["words"].append(dict(text="数量单位 件", x=120, y=45, width=125, height=15))
    c = propose(p["rows"], pages=[p])
    assert [row["unit"] for row in c["lines"]] == ["套", ""]
