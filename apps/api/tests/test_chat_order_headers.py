from factoryflow.modules.documents.domain.candidate import propose
from factoryflow.modules.documents.public import chat_header_view


def extraction(rows):
    return {
        "status": "ready",
        "source_id": "synthetic-source",
        "pages": [{"number": 1, "rows": rows, "text": "\n".join(rows)}],
        "candidate": propose(rows),
    }


def test_explicit_ocr_rows_only_restore_labeled_headers():
    data = {
        "pages": [
            {
                "rows": [
                    "客 户 名 称 ： 合 成 样 单 厂",
                    "订 单 号 ： 8888",
                    "订 单 日 期 ： 2026 年 1 1 月 19 日",
                    "交 期 ： 2026 年 12 月 8 日",
                    "币 种 ： 人 民 币",
                ]
            }
        ],
        "candidate": {"order_number": "", "business_date": "", "lines": [{"quantity": "12 ． 5"}]},
    }
    result = chat_header_view(data)["candidate"]
    assert (
        result["customer_name"],
        result["order_number"],
        result["business_date"],
        result["due_date"],
        result["currency"],
    ) == ("合成样单厂", "8888", "2026-11-19", "2026-12-08", "CNY")
    assert result["lines"] == [{"quantity": "12 ． 5"}]
    assert data["candidate"]["order_number"] == ""


def test_conflicting_or_invalid_headers_remain_unfilled():
    result = chat_header_view(
        {
            "candidate": {"business_date": "2026-11-19"},
            "pages": [
                {
                    "rows": [
                        "客户名称：甲",
                        "客户名称：乙",
                        "订单号：SYN ． 8",
                        "交期：2026/02/30",
                        "订单日期：2020/01/01",
                    ]
                }
            ],
        }
    )["candidate"]
    assert result == {"business_date": "2026-11-19"}


def test_explicit_detail_count_detects_omitted_unknown_unit_without_mutating_trace():
    import copy

    detail = extraction(["明细行数：2", "合成垫片 100 件", "合成辅料 8 袋"])
    before = copy.deepcopy(detail)
    assert len(detail["candidate"]["lines"]) == 1
    view = chat_header_view(detail)
    assert "CHAT_DETAIL_COUNT_MISMATCH" in {w["code"] for w in view["warnings"]}
    assert detail == before
    assert len(view["candidate"]["lines"]) == 1


def test_plain_rows_show_omission_even_without_explicit_count():
    detail = extraction(["合成垫片 100 件", "合成辅料 8 袋"])
    view = chat_header_view(detail)
    assert "CHAT_DETAIL_ROW_OMITTED" in {w["code"] for w in view["warnings"]}
    assert "actual_line_count" not in view


def test_normal_unlabelled_washer_and_metadata_are_not_counted_as_missing_lines():
    detail = extraction(
        [
            "合成垫片 100 件",
            "订单日期：2026-11-19",
            "标题：合成样单 12 页",
            "备注：合成辅料 8 袋",
            "联系人 合成人 1 位",
            "合计 100 件",
            "交期：2026-12-01",
            "名称 数量 单位",
            "第1页 共1页",
        ]
    )
    assert not chat_header_view(detail).get("warnings")


def test_matching_declared_count_and_multiple_normal_rows_do_not_warn():
    detail = extraction(["明 细 行 数 ： 2", "合成垫片 100 件", "合成轴 12 PCS"])
    assert not chat_header_view(detail).get("warnings")


def test_unknown_row_does_not_warn_if_explicit_table_candidate_already_covers_it():
    detail = extraction(["合成垫片 100 件", "合成辅料 8 袋"])
    detail["candidate"]["lines"].append({"description": "合成辅料", "quantity": "8", "unit": "袋"})
    assert not chat_header_view(detail).get("warnings")


def test_explicit_page_total_proves_missing_page_but_footer_numbers_do_not():
    detail = extraction(["合成垫片 100 件", "第1页 共6页"])
    assert "CHAT_PAGE_COVERAGE_UNRESOLVED" in {
        w["code"] for w in chat_header_view(detail)["warnings"]
    }
    detail = extraction(["合成垫片 100 件", "备注：附件共6页", "合同版本 6 页"])
    assert not chat_header_view(detail).get("warnings")


def test_existing_table_coverage_evidence_survives_and_view_is_idempotent():
    detail = extraction(["合成垫片 100 件", "合成辅料 8 袋"])
    detail["warnings"] = [{"code": "SYNTHETIC_EXISTING"}]
    detail["candidate"]["warnings"] = [{"code": "TABLE_COVERAGE_UNRESOLVED", "page": 1}]
    view = chat_header_view(detail)
    assert view["warnings"][0] == {"code": "SYNTHETIC_EXISTING"}
    assert view["candidate"]["warnings"] == detail["candidate"]["warnings"]
    assert chat_header_view(view) == view


def test_view_warning_reaches_existing_chat_card_source_coverage_gate():
    from factoryflow.modules.orders.application.chat_card import build_chat_card

    detail = chat_header_view(extraction(["合成垫片 100 件", "合成辅料 8 袋"]))
    card = build_chat_card(
        extraction=detail,
        order={
            "customer_id": "synthetic-customer",
            "order_number": "SYN-001",
            "business_date": "2026-11-19",
            "currency": "CNY",
            "lines": detail["candidate"]["lines"],
        },
        customer_name="Synthetic Customer",
        known_customer=True,
        historical_units={},
        duplicate_order_numbers=[],
    )
    assert "SOURCE_COVERAGE" in {question["code"] for question in card["questions"]}
