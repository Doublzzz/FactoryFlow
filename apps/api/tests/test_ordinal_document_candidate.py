"""Frozen examples for ordinal tables, printed evidence and ambiguous quantities."""

from copy import deepcopy

from factoryflow.modules.documents.domain.candidate import propose


def page(headers, rows):
    words = []
    for y, cells in [(20, headers), *rows]:
        for col, text in enumerate(cells):
            if text:
                words.append(dict(text=text, x=col * 160 + 10, y=y, width=100, height=16))
    return dict(number=1, rows=[" ".join(cells) for _, cells in rows], lines=[dict(words=words)])


def test_explicit_ordinals_split_wrapped_rows_and_capture_source_evidence():
    p = page(
        ["序号", "料号", "品名", "规格", "数量", "单位", "单价", "金额", "交期"],
        [
            (60, ["1", "SYN-X", "合成片", "M8", "10", "件", "2.50", "25.00", "2026-12-03"]),
            (110, ["2", "SYN-X", "合成片", "M8", "20", "件", "2.50", "50.00", "2026-12-04"]),
            (160, ["合计", "", "", "", "30件", "", "", "CNY 75.00", ""]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert len(c["lines"]) == 2
    assert [r["quantity"] for r in c["lines"]] == ["10", "20"]
    assert c["printed_total_quantity"] == "30"
    assert c["printed_total_amount"] == "75.00"
    assert [r["ordinal"] for r in c["printed_rows"]] == [1, 2]
    assert c.get("printed_line_count") is None
    assert c["printed_rows"][1]["due_date"] == "2026-12-04"
    assert [row["due_date"] for row in c["lines"]] == ["2026-12-03", "2026-12-04"]


def test_stacked_identity_and_quantity_cells_keep_unknown_amendment_blank():
    p = page(
        ["项次", "品名／厂商料号", "数量", "含税单价", "含税金额"],
        [
            (38, ["", "品名规格", "单位", "(元)", "(元)"]),
            (70, ["", "合成连接件", "500", "", ""]),
            (90, ["1", "SYN-Z", "涂改", "0.86", "559.00"]),
            (112, ["", "24AWG 白色", "件", "", ""]),
            (160, ["合计", "", "650件", "", "559.00"]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert len(c["lines"]) == 1
    r = c["lines"][0]
    assert (r["item_name"], r["item_code"], r["specification"]) == (
        "合成连接件",
        "SYN-Z",
        "24AWG 白色",
    )
    assert r["quantity"] == ""
    assert "QUANTITY_AMENDED" in r["review_reasons"]


def test_amount_mismatch_is_local_and_no_inferred_replacement_quantity():
    p = page(
        ["序号", "料号", "品名", "数量", "单价", "金额"],
        [
            (60, ["1", "SYN-X", "合成片", "006", "0.315", "283.50"]),
            (110, ["2", "SYN-Y", "合成件", "10", "2.50", "25.00"]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert c["lines"][0]["quantity"] == "006"
    assert c["lines"][0]["review_reasons"] == ["ROW_AMOUNT_MISMATCH"]
    assert not c["lines"][1].get("review_reasons")


def test_page_subtotals_are_never_added_to_grand_total():
    p = page(["序号", "料号", "品名", "数量"], [(60, ["1", "SYN-X", "合成件", "10"])])
    p["rows"] += ["本頁小計 10件 CNY 20.00", "全單合計 30件 CNY 60.00", "明细行数：3"]
    c = propose(p["rows"], pages=[p, dict(p, number=2)])
    assert c["printed_total_quantity"] == "30"
    assert c["printed_total_amount"] == "60.00"
    assert c["printed_line_count"] == 3


def test_skew_projection_is_read_only_and_preserves_independent_ordinals():
    p = page(
        ["序号", "料号", "品名", "数量", "单价", "金额"],
        [
            (80, ["1", "SYN-S", "合成片", "10", "2.50", "25.00"]),
            (140, ["2", "SYN-T", "合成件", "20", "2.50", "50.00"]),
        ],
    )
    for w in p["lines"][0]["words"]:
        x, y, width, height = w["x"], w["y"], w["width"], w["height"]
        w["y"] = y + x * 0.04
        w["polygon"] = [
            [x, y + x * 0.04],
            [x + width, y + (x + width) * 0.04],
            [x + width, y + (x + width) * 0.04 + height],
            [x, y + x * 0.04 + height],
        ]
    before = deepcopy(p)
    c = propose(p["rows"], pages=[p])
    assert [r["quantity"] for r in c["lines"]] == ["10", "20"]
    assert [r["ordinal"] for r in c["printed_rows"]] == [1, 2]
    assert p == before


def test_conflicting_printed_totals_are_not_selected_or_added():
    c = propose(["合计数量 10件 CNY 25.00", "合计数量 20件 CNY 50.00"])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


def test_repeated_tables_fall_back_without_losing_second_table():
    p = page(
        ["序号", "料号", "品名", "数量"],
        [
            (70, ["1", "SYN-A", "合成片", "10"]),
            (150, ["序号", "料号", "品名", "数量"]),
            (200, ["1", "SYN-B", "合成件", "20"]),
        ],
    )
    c = propose(p["rows"], pages=[p])
    assert [r.get("item_code") for r in c["lines"]] == ["SYN-A", "SYN-B"]


def test_quantity_footer_followed_by_date_or_count_is_not_printed_money():
    for footer in (
        "合计数量 10件 交期 2026-12-03",
        "合计数量 10件 明细行数 2",
        "合计数量 10件 25.00",
    ):
        c = propose([footer])
        assert c["printed_total_quantity"] == "10"
        assert "printed_total_amount" not in c


def test_explicit_amount_labels_and_currency_markers_remain_evidence():
    for footer in (
        "合计数量 10件 合计金额 25.00",
        "合计数量 10件 CNY 25.00",
        "合计数量 10件 25.00元",
    ):
        c = propose([footer])
        assert c["printed_total_quantity"] == "10"
        assert c["printed_total_amount"] == "25.00"


def test_excessive_printed_line_count_is_ignored_without_aborting_extraction():
    c = propose(["明细行数：" + "9" * 5000, "合计数量 10件 CNY 25.00"])
    assert "printed_line_count" not in c
    assert c["printed_total_amount"] == "25.00"
    assert propose(["明细行数：12"])["printed_line_count"] == 12


def test_bare_table_totals_use_columns_without_identity_or_unit_price():
    p = page(
        ["料号", "品名", "数量", "单价", "金额"],
        [
            (70, ["SYN-P", "合成支架", "17", "4", "68"]),
            (120, ["合计", "", "19", "", "83.20"]),
        ],
    )
    before = deepcopy(p)
    c = propose(p["rows"], pages=[p])
    assert c["printed_total_quantity"] == "19"
    assert c["printed_total_amount"] == "83.20"
    assert p == before


def test_geometric_subtotal_multipage_conflict_and_amendment_are_conservative():
    headers = ["品名", "数量", "金额"]
    for label in ("本页小计", "手写合计", "合计 涂改"):
        p = page(headers, [(70, [label, "47", "93.00"])])
        c = propose(p["rows"], pages=[p])
        assert "printed_total_quantity" not in c
        assert "printed_total_amount" not in c
    p = page(headers, [(70, ["合计", "47", "93.00"])])
    assert "printed_total_quantity" not in propose(p["rows"], pages=[p, p])
    p = page(headers, [(70, ["全单合计", "47", "93.00"])])
    assert propose(p["rows"], pages=[p, p])["printed_total_amount"] == "93.00"
    p["rows"].append("合计数量 49件 CNY 95.00")
    c = propose(p["rows"], pages=[p])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


def test_rmb_currency_preserves_conflict_and_label_boundaries():
    assert propose(["币种：人民币"])["currency"] == "CNY"
    assert propose(["币种：人民币 序号 品名 数量 单价 金额"])["currency"] == "CNY"
    assert propose(["币种：人民币 未知文字 数量"])["currency"] == ""
    assert propose(["币种：人民币 订单号：SYN-Q"])["currency"] == "CNY"
    assert propose(["币种：人民币", "Currency: USD"])["currency"] == ""
    assert propose(["金额：12元"])["currency"] == ""
    assert propose(["Currency converter 2 PCS"])["currency"] == ""


def test_explicitly_amended_footer_does_not_supply_document_totals():
    c = propose(["合计 手写数量 47件 CNY 93.00"])
    assert "printed_total_quantity" not in c
    assert "printed_total_amount" not in c


def test_extended_headers_grid_right_aligned_totals_and_crossing_word():
    headers = [
        "序号",
        "存货编码",
        "存货名称",
        "规格型号",
        "数量",
        "单价",
        "金额",
        "税率",
        "交货日期",
    ]
    p = page(
        headers,
        [
            (70, ["1", "SYN-R", "合成端子", "Z2", "23", "3", "69", "0", "2026-12-09"]),
            (130, ["合计", "", "", "", "27.00", "", "84.50", "", ""]),
        ],
    )
    edges = [i * 160 for i in range(10)]
    p["table_grids"] = [dict(x_edges=edges, y_edges=[50, 110, 160])]
    words = p["lines"][0]["words"]
    for w in words:
        if w["y"] == 130 and w["text"] in ("27.00", "84.50"):
            w["x"] += 90
            w["width"] = 55
    c = propose(p["rows"], pages=[p])
    assert len(c["lines"]) == 1
    assert c["printed_total_quantity"] == "27.00"
    assert c["printed_total_amount"] == "84.50"
    words.append(dict(text="9", x=795, y=130, width=20, height=16))
    c = propose(p["rows"], pages=[p])
    assert "printed_total_quantity" not in c
    assert c["printed_total_amount"] == "84.50"


def test_equal_numeric_printings_are_not_conflicts_and_payment_terms_bound_currency():
    c = propose(["合计数量 27件 CNY 84.50", "合计数量 27.00件 CNY 84.500"])
    assert c["printed_total_quantity"] in ("27", "27.00")
    assert c["printed_total_amount"] in ("84.50", "84.500")
    assert propose(["币种：人民币 付款条件：月结"])["currency"] == "CNY"
