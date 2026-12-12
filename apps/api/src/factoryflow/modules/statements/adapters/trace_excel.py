"""Local search identifiers; no links, private paths, or inferred feedback."""


def add_trace_index(book, snapshot):
    # Only newly created snapshots opt in; regeneration of old exports stays unchanged.
    if snapshot.get("trace_index_version") != 1:
        return
    english = snapshot.get("locale") == "en"
    sheet = book.create_sheet("FF trace" if english else "FF回查")
    sheet.append(
        [
            "In FF: Customer statements → select customer → Trace lookup → "
            "choose this Excel or paste the export ID."
            if english
            else "在 FF 客户对账中选客户，点“对账倒查”下的“选择原版 Excel”，也可粘贴下方导出编号。"
        ]
    )
    sheet.append(["Export ID" if english else "导出编号", snapshot["id"]])
    sheet.append(
        [
            "Source index" if english else "来源回查索引",
            "Order" if english else "订单编号",
            "Delivery date" if english else "送货日期",
            "External number" if english else "外部单号",
        ]
    )
    data = snapshot["statement"]
    for line in data["lines"] + data.get("settlement_lines", []):
        if line["status"] != "included":
            continue
        values = [
            f"FF:{line['delivery_id']}:{line['order_line_id']}",
            line["source"].get("order_number"),
            line["source"]["delivery_date"],
            line.get("external_document_number", ""),
        ]
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if cell.value is not None:
                cell.data_type = "s"
    for column, width in (("A", 88), ("B", 40), ("C", 18), ("D", 35)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A4"
