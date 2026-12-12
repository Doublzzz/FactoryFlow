"""Synthetic header metadata examples; no OCR inference or business writes."""

import pytest
from factoryflow.modules.documents.domain.candidate import propose


def test_multiple_non_start_headers_keep_raw_rows_and_merchandise():
    rows = [
        "Synthetic supplier 订单编号： Syn_OoI-07.2/A 订单日期：2026-2-3 客户名称：匿名公司",
        "Synthetic material 1.125 KG",
    ]
    original = list(rows)
    result = propose(rows)
    assert result["order_number"] == "Syn_OoI-07.2/A"
    assert result["business_date"] == "2026-02-03"
    assert rows == original
    assert result["lines"] == propose([rows[1]])["lines"]


@pytest.mark.parametrize(
    "label",
    ["订单号", "客户订单号", "采购订单号", "订单编号", "采购单号", "Order No.", "Order Number"],
)
@pytest.mark.parametrize("separator", [": ", "：", "  "])
def test_order_labels_allow_explicit_same_row_value(label, separator):
    assert propose([f"Synthetic header {label}{separator}SYN-007"])["order_number"] == "SYN-007"


@pytest.mark.parametrize(
    "label", ["订单日期", "下单日期", "采购日期", "日期", "Order Date", "Date"]
)
@pytest.mark.parametrize("literal", ["2024-2-29", "2024/2/29", "2024.2.29", "2024年2月29日"])
def test_date_labels_and_calendar_checked_formats(label, literal):
    result = propose([f"Synthetic header {label}: {literal}"])
    assert result["business_date"] == "2024-02-29"


@pytest.mark.parametrize(
    "literal",
    ["2026-2-29", "2026/13/1", "2026.0.3", "2026年4月31日", "2-3", "2026-2-3x", "2026-2-3 4"],
)
def test_invalid_dates_remain_empty(literal):
    assert propose([f"订单日期: {literal}"])["business_date"] == ""


@pytest.mark.parametrize(
    "label", ["交货日期", "送货日期", "签字日期", "发货日期", "预计日期", "Delivery Date", "Update"]
)
def test_other_date_labels_do_not_supply_business_date(label):
    assert propose([f"{label}: 2026-02-03"])["business_date"] == ""


def test_identical_duplicates_allowed_and_conflicts_rejected_globally():
    identical = propose(
        ["订单号: SYN-007", "采购单号: SYN-007", "日期: 2026/2/3", "Order Date: 2026-02-03"]
    )
    assert identical["order_number"] == "SYN-007"
    assert identical["business_date"] == "2026-02-03"
    for rows in (
        ["订单号: SYN-007", "订单号: SYN-008"],
        ["订单号: SYN-007 采购单号: SYN-008"],
    ):
        assert propose(rows)["order_number"] == ""
    for rows in (
        ["日期: 2026-02-03", "订单日期: 2026-02-04"],
        ["订单日期: 2026-02-03 Date: 2026/2/4"],
    ):
        assert propose(rows)["business_date"] == ""


@pytest.mark.parametrize(
    "literal",
    [
        "SYN 007",
        "SYN-007 anonymous customer",
        "SYN-007客户",
        "SYN#007",
        "SYN-007/",
        "-SYN-007",
        "SYN-007;",
        "X" * 101,
    ],
)
def test_malformed_or_continued_codes_are_rejected_without_truncation(literal):
    assert propose([f"订单编号: {literal}"])["order_number"] == ""


def test_bounded_code_and_labeled_following_metadata():
    assert propose([f"订单编号: {'X' * 100}"])["order_number"] == "X" * 100
    assert propose(["订单编号: SYN-007 客户名称: 匿名公司"])["order_number"] == "SYN-007"
    assert propose(["订单编号: SYN-007; 交货日期: 2026-03-01"])["order_number"] == "SYN-007"


def test_no_unlabeled_or_adjacent_row_guesses_or_joined_values():
    result = propose(["SYN-007 2026-02-03", "订单编号:", "SYN-008", "订单日期:", "2026-02-04"])
    assert result["order_number"] == result["business_date"] == ""
    assert propose(["订单编号SYN-007", "订单日期2026-02-03"])["business_date"] == ""
    assert propose(["订单编号SYN-007"])["order_number"] == ""


def test_header_metadata_never_becomes_merchandise_fallback():
    assert propose(["订单编号: SYN-007 12 KG", "订单日期: 2026-02-03 12 KG"])["lines"] == []


def test_whitespace_date_separator_and_page_merchandise_are_preserved():
    rows = ["Synthetic header 订单日期  2026/2/3", "Synthetic material 2 PCS"]
    page = {"number": 1, "rows": rows, "blocks": []}
    result = propose(rows, pages=[page])
    assert result["business_date"] == "2026-02-03"
    assert result["lines"] == propose([rows[1]])["lines"]


@pytest.mark.parametrize("label", ["採購單號 PO NO.", "采购单号 / PO No.", "PO Number", "PO NO."])
def test_bilingual_po_metadata_preserves_ambiguous_literal_characters(label):
    assert propose([f"{label}：P00O-7"])["order_number"] == "P00O-7"
    assert propose([f"备注：{label}：P00O-7"])["order_number"] == ""
    assert propose([f"{label}：P00O-7", "订单号：PO0O-7"])["order_number"] == ""


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ("币种 人民币 CNY", "CNY"),
        ("订单日期：2027-03-09 币种：人民币CNY", "CNY"),
        ("币种：美元usd", "USD"),
        ("计价方式 人民币CNY，含税", "CNY"),
        ("币种 人民币CNY 数量单位件", "CNY"),
        ("币种：人民币USD", ""),
        ("币种：美元CNY", ""),
        ("Currency: RMBCNY", ""),
        ("币种：人民币CNY待确认", ""),
        ("备注：币种：人民币CNY", ""),
        ("币种 人民币 CNY 数量单位件", "CNY"),
        ("幣別 美元 USD 數量單位KG", "USD"),
        ("币种 CNY 数量单位 套", "CNY"),
        ("币种 人民币 USD 数量单位件", ""),
        ("币种 人民币 CNY 数量单位件 待讨论", ""),
        ("币种 人民币 CNY 数量单位特殊", ""),
        ("备注：币种 人民币 CNY 数量单位件", ""),
        ("Currency: USd", "USD"),
        ("结算币种 / CURRENCY 美元 USD", "USD"),
        ("计价方式 人民币 CNY，含税 开单日期 2028-02-29", "CNY"),
        ("数量单位：米 单价：含税人民币元/米 金额：含税人民币元（CNY)", "CNY"),
        ("单价：美元 (USD)", "USD"),
        ("金额：74.30 美元 (USD)", ""),
        ("参考金额：美元 (USD)", ""),
        ("备注：金额：美元 (USD)", ""),
        ("计价方式 人民币 USD，含税", ""),
        ("币种：人民币 EUR", ""),
        ("币种 人民币 CNY 待核", ""),
        ("付款 Currency: CNY", ""),
        ("付款币种：美元", ""),
        ("费用：美元 USD", ""),
    ],
)
def test_explicit_price_currency_requires_a_consistent_whole_field(row, expected):
    assert propose([row])["currency"] == expected


def test_currency_conflicts_and_non_currency_pricing_methods_remain_unresolved():
    assert propose(["币种 人民币 CNY", "单价：美元 (USD)"])["currency"] == ""
    assert propose(["Currency: USD", "币种 人民币 USD"])["currency"] == ""
    assert propose(["Currency: USD", "币种 人民币USD"])["currency"] == ""
    assert propose(["Currency: USD", "计价方式：按件"])["currency"] == "USD"
    assert (
        propose(["计价方式 人民币 CNY，含税 开单日期 2028-02-29"])["business_date"] == "2028-02-29"
    )


@pytest.mark.parametrize(
    ("label", "dx", "dy", "suffix", "expected"),
    [
        ("订单日期", 5, -3, "", "2027-03-06"),
        ("訂單日期", 7, 2, "", "2027-03-06"),
        ("订单日期", 180, 0, "", ""),
        ("订单日期", 4, 18, "", ""),
        ("订单日期", 5, -3, "4", ""),
        ("咱们的订单日期", 4, 0, "", ""),
        ("交货日期", 4, 0, "", ""),
        ("发货日期", 4, 0, "", ""),
    ],
)
def test_adjacent_printed_order_date_boxes_must_be_on_the_same_line(
    label, dx, dy, suffix, expected
):
    from test_ordinal_document_candidate import page

    p = page(["序号", "料号", "品名", "数量"], [(72, ["1", "XX7", "合成线", "8"])])
    for word in p["lines"][0]["words"]:
        word["y"] += 90
    words = p["lines"][0]["words"]
    words.extend(
        [
            dict(text=label, x=180, y=59, width=100, height=16),
            dict(text="2027/03/06", x=280 + dx, y=59 + dy, width=100, height=16),
        ]
    )
    if suffix:
        words.append(dict(text=suffix, x=397, y=59 + dy, width=26, height=16))
    rows = ["合成供方 2027/03/06", "数量单位 米 " + label, *p["rows"]]
    assert propose(rows, pages=[p])["business_date"] == expected
    if expected:
        assert propose(["日期：2027-05-03", *rows], pages=[p])["business_date"] == ""
        words.append(dict(text="备注：", x=98, y=59, width=75, height=16))
        assert propose(rows, pages=[p])["business_date"] == ""
