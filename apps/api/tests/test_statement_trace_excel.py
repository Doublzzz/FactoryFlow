"""New search metadata preserves the original printable content and exact text."""

from io import BytesIO

import pytest
from factoryflow.modules.statements.adapters.excel import render_excel
from openpyxl import load_workbook
from test_statement_customer_templates import custom_snapshot, template_file
from test_statement_excel import snapshot


@pytest.mark.parametrize("layout", ["standard-v1", "delivery-v1", "customer-v1"])
def test_index_preserves_main_sheet_values_styles_print_and_legacy_snapshot(layout):
    data = custom_snapshot() if layout == "customer-v1" else snapshot()
    data["template_id"] = layout
    line = data["statement"]["lines"][0]
    line["order_line_id"] = "synthetic-line"
    line["source"]["order_number"] = "=SYNTHETIC()"
    line["external_document_number"] = "=SYN-EXTERNAL()"
    template = template_file() if layout == "customer-v1" else None
    old = load_workbook(BytesIO(render_excel(data, template)))
    new = load_workbook(BytesIO(render_excel(data | {"trace_index_version": 1}, template)))
    assert len(old.worksheets) == 1 and len(new.worksheets) == 2
    before, after = old.active, new.active
    assert before.title == after.title
    assert str(before.print_area) == str(after.print_area)
    assert before.print_title_rows == after.print_title_rows
    assert before.page_setup == after.page_setup
    assert before.page_margins == after.page_margins
    assert str(before.oddFooter) == str(after.oddFooter)
    assert list(before.values) == list(after.values)
    for row in before:
        for cell in row:
            target = after[cell.coordinate]
            assert cell._style == target._style
            assert cell.data_type == target.data_type
    index = new["FF回查"]
    assert index["A4"].value == "FF:synthetic-delivery:synthetic-line"
    assert index["B4"].value == "=SYNTHETIC()" and index["B4"].data_type == "s"
    assert index["D4"].value == "=SYN-EXTERNAL()" and index["D4"].data_type == "s"
    assert not any(c.hyperlink or c.data_type == "f" for row in index for c in row)
