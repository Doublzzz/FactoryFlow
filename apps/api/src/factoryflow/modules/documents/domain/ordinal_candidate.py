"""Ordinal and header evidence for locally read tables; source text stays untouched."""

import re
from bisect import bisect_right
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from statistics import median

from factoryflow.kernel.quantity import confirm_quantity
from factoryflow.modules.documents.domain.chat_headers import labeled_value
from factoryflow.modules.documents.domain.table_candidate import _LABELS, _bounds, _header_at, _rows

_EXTRA = {
    "ordinal": ("序号", "序", "项次", "項次", "行序", "no", "item"),
    "item_code": ("料號", "料品编码", "partno"),
    "description": ("料品名称",),
    "specification": ("料品规格",),
    "combined_description": ("品名规格", "品名規格", "品名型号规格"),
    "stacked_identity": ("品名厂商料号",),
    "quantity": ("數量",),
    "unit": ("單位", "uint"),
    "source_unit_price": ("含稅單價", "单价price"),
    "source_amount": ("含稅金額", "金额amount"),
    "due_date": ("交期", "交货日期", "交貨日期", "deliverydate", "due"),
    "work_order": ("制令号", "制令號", "工单号", "工單號"),
    "tax_rate": ("税率", "稅率"),
}
_LABEL_MAP = {label: kind for kind, labels in _LABELS.items() for label in labels}
_LABEL_MAP.update({label: kind for kind, labels in _EXTRA.items() for label in labels})
_END = re.compile(
    r"^(?:本[页頁]小[计計]|全[单單]合[计計]|合[计計]|[总總][计計]|小[计計]|订购总数|"
    r"供应商确认|供方确认|采购经办|备注|交易条款说明|条款|[续續]下[页頁]|"
    r"(?:page\s+subtotal|order\s+total|grand\s+total|subtotal|total|notes?)\b)",
    re.I,
)
_NUM = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _label(text):
    return re.sub(r"[\s.:：/_／・·\-]", "", text).lower()


def _project(page):
    words = [
        w for line in page.get("layout_lines", page.get("lines", [])) for w in line.get("words", [])
    ]
    slopes = []
    for w in words:
        polygon = w.get("polygon", [])
        if len(polygon) == 4 and polygon[1][0] - polygon[0][0] > w["height"] * 2:
            slope = (polygon[1][1] - polygon[0][1]) / (polygon[1][0] - polygon[0][0])
            if abs(slope) <= 0.15:
                slopes.append(slope)
    slope = median(slopes) if len(slopes) >= 5 else 0
    if abs(slope) < 0.008:
        slope = 0
    # Project layout only. The original polygons, page image and OCR payload remain evidence.
    return [dict(w, y=w["y"] - slope * (w["x"] + w["width"] / 2), original=w) for w in words]


def _text(words):
    return " ".join(
        " ".join(w["text"] for w in row) for row in _rows({"lines": [{"words": words}]})
    )


def _unique_number(words):
    text = _text(words).strip()
    return text if _NUM.fullmatch(text) else None


def _cell_rows(words):
    return [_text(row) for row in _rows({"lines": [{"words": words}]})]


def _printed_order_dates(words, header):
    """Recover only an explicit date pair on the same physical line above the table."""
    above = [w for w in words if w["y"] + w["height"] <= header["y"]]
    labels = {"订单日期", "訂單日期", "下单日期", "开单日期", "采购日期"}
    if not any(w["text"].rstrip(" :：") in labels for w in above):
        return
    for row in _rows({"lines": [{"words": above}]}):
        if any(re.search(r"备注|说明|\bnotes?\b", w["text"], re.I) for w in row):
            continue
        for i, label in enumerate(row[:-1]):
            if label["text"].rstrip(" :：") not in labels:
                continue
            value = row[i + 1]
            h = min(label["height"], value["height"])
            if not 0 <= value["x"] - label["x"] - label["width"] <= 2 * h:
                continue
            if abs(label["y"] - value["y"]) > h / 2:
                continue
            if i + 2 < len(row) and row[i + 2]["x"] - value["x"] - value["width"] < 2 * h:
                continue
            if parsed := labeled_value("business_date", value["text"].strip()):
                yield parsed


def printed_unit_value(label):
    """The label may touch its value after a scan is rescaled."""
    match = re.fullmatch(r"(?:数量单位|數量單位)\s*(?:[:：]\s*)?(\S+)", label.strip())
    if match and confirm_quantity("1", match[1]).policy.mode != "UNKNOWN":
        return match[1]
    return ""


def _printed_quantity_unit(words, header):
    """A single explicit label above this table, never a unit inferred from totals."""
    values = [
        w["text"].strip()
        for w in words
        if 0 < header["y"] - w["y"] <= 6 * header["height"]
        and w["text"].strip().startswith(("数量单位", "數量單位"))
    ]
    return printed_unit_value(values[0]) if len(values) == 1 else ""


def ordinal_table(page, *, line_limit=200):
    """Use only an observed ordinal header and independently located row ordinals.

    Tables lacking this extra structural evidence stay on the existing parser.
    """
    words = _project(page)
    ordinal_headers = [w for w in words if _LABEL_MAP.get(_label(w["text"])) == "ordinal"]
    # Multiple vertically separate tables retain the existing regional parser.
    # Do not let the first ordinal header claim the rest of the page.
    if (
        ordinal_headers
        and max(w["y"] for w in ordinal_headers) - min(w["y"] for w in ordinal_headers)
        > max(w["height"] for w in ordinal_headers) * 3
    ):
        return None
    for ordinal_header in ordinal_headers:
        h = ordinal_header["height"]
        header_words = [w for w in words if abs(w["y"] - ordinal_header["y"]) <= h * 2]
        recognized = [(w, _LABEL_MAP.get(_label(w["text"]))) for w in header_words]
        recognized = [(w, k) for w, k in recognized if k and k != "ignored"]
        if len(recognized) < 4 or not any(k == "quantity" for _, k in recognized):
            continue
        cells = []
        for word, kind in sorted(recognized, key=lambda pair: pair[0]["x"]):
            center = word["x"] + word["width"] / 2
            cell = next((c for c in cells if abs(c[0] - center) <= h), None)
            if cell is None:
                cells.append([center, [(word, kind)]])
            else:
                cell[1].append((word, kind))
        columns = []
        for center, labels in cells:
            kinds = {k for _, k in labels}
            if "stacked_identity" in kinds:
                kind = "stacked_identity"
            elif {"item_code", "description"} <= kinds:
                kind = "stacked_name_code"
            elif {"quantity", "unit"} <= kinds:
                kind = "quantity_unit"
            elif kinds == {"work_order", "due_date"}:
                kind = "work_order_due_date"
            elif "combined_description" in kinds:
                kind = "combined_description"
            elif len(kinds) == 1:
                kind = next(iter(kinds))
            else:
                continue
            columns.append((center, kind))
        kinds = [kind for _, kind in columns]
        if not set(kinds) & {
            "description",
            "combined_description",
            "stacked_identity",
            "stacked_name_code",
        }:
            continue
        if (
            kinds.count("ordinal") != 1
            or sum(k in ("quantity", "quantity_unit") for k in kinds) != 1
        ):
            continue
        if any(kinds.count(k) > 1 for k in set(kinds)):
            continue
        header_end = max(w["y"] + w["height"] for w, _ in recognized)
        centers = [c for c, _ in columns]
        xs = [
            float("-inf"),
            *[(a + b) / 2 for a, b in zip(centers, centers[1:], strict=False)],
            float("inf"),
        ]
        # A broad identity or code heading may not be centered over a short code.
        # Use the observed gap after the ordinal label, so short left-aligned
        # codes are not swallowed by the ordinal column.
        ordinal_edge = kinds.index("ordinal") + 1
        if ordinal_edge < len(kinds):
            if kinds[ordinal_edge] in ("item_code", "stacked_identity", "stacked_name_code"):
                left_labels = [w for w, k in recognized if k == "ordinal"]
                right_labels = [
                    w
                    for w, k in recognized
                    if k in ("stacked_identity", "combined_description", "description", "item_code")
                    and abs(w["x"] + w["width"] / 2 - centers[ordinal_edge]) <= h
                ]
                left = max(w["x"] + w["width"] for w in left_labels)
                right = min((w["x"] for w in right_labels), default=left)
                if left < right:
                    xs[ordinal_edge] = (left + right) / 2
        # Grid columns are stronger than centered header labels. A grid may start
        # at the body below a bilingual header, or include the header itself.
        grids = [
            g
            for g in page.get("table_grids", [])
            if len(g.get("x_edges", [])) == len(columns) + 1
            and abs(g["y_edges"][0] - header_end) < h * 8
        ]
        if grids:
            xs = min(grids, key=lambda g: abs(g["y_edges"][0] - header_end))["x_edges"]
        oi = kinds.index("ordinal")
        anchors = sorted(
            [
                w
                for w in words
                if w["y"] >= header_end
                and xs[oi] < w["x"] + w["width"] / 2 < xs[oi + 1]
                and re.fullmatch(r"[1-9][0-9]{0,3}", w["text"].strip())
            ],
            key=lambda w: w["y"],
        )
        if not anchors:
            continue
        footer_y = min(
            (w["y"] for w in words if w["y"] >= header_end and _END.match(w["text"].strip())),
            default=float("inf"),
        )
        anchors = [w for w in anchors if w["y"] < footer_y]
        if not anchors:
            continue
        ys = [
            header_end,
            *[
                (a["y"] + a["height"] / 2 + b["y"] + b["height"] / 2) / 2
                for a, b in zip(anchors, anchors[1:], strict=False)
            ],
            footer_y,
        ]
        table_unit = (
            ""
            if {"unit", "quantity_unit"} & set(kinds)
            else _printed_quantity_unit(words, ordinal_header)
        )
        lines, evidence = [], []
        for index, anchor in enumerate(anchors[:line_limit]):
            band = [
                w
                for w in words
                if ys[index] <= w["y"] + w["height"] / 2 < ys[index + 1]
                and xs[0] < w["x"] + w["width"] / 2 < xs[-1]
            ]
            fields = {}
            for w in band:
                fields.setdefault(
                    kinds[bisect_right(xs[1:-1], w["x"] + w["width"] / 2)], []
                ).append(w)
            if "work_order_due_date" in fields:
                for words_in_cell in _rows({"lines": [{"words": fields["work_order_due_date"]}]}):
                    kind = (
                        "due_date"
                        if labeled_value("due_date", _text(words_in_cell))
                        else "work_order"
                    )
                    fields.setdefault(kind, []).extend(words_in_cell)
            code = _text(fields.get("item_code", []))
            name = _text(fields.get("description", []))
            spec = _text(fields.get("specification", []))
            if fields.get("combined_description"):
                parts = _cell_rows(fields["combined_description"])
                name, spec = parts[0], " ".join(parts[1:])
            for kind in ("stacked_identity", "stacked_name_code"):
                if fields.get(kind):
                    parts = _cell_rows(fields[kind])
                    name = parts[0]
                    code = parts[1] if len(parts) > 1 else ""
                    spec = " ".join(parts[2:]) if len(parts) > 2 else spec
            qwords = fields.get("quantity_unit", fields.get("quantity", []))
            unit = _text(fields.get("unit", [])) or table_unit
            reasons = []
            if "quantity_unit" in fields:
                numeric = [w for w in qwords if _NUM.fullmatch(w["text"].strip())]
                units = [
                    w
                    for w in qwords
                    if w["text"].strip()
                    in ("件", "个", "pcs", "PCS", "只", "套", "片", "米", "kg", "KG")
                ]
                other = [w for w in qwords if w not in numeric and w not in units]
                quantity = numeric[0]["text"].strip() if len(numeric) == 1 and not other else ""
                unit = _text(units)
                if other or len(numeric) > 1:
                    reasons.append("QUANTITY_AMENDED")
            else:
                quantity = _unique_number(qwords) or ""
            if not quantity and not reasons:
                reasons.append("QUANTITY_UNREADABLE")
            price = _unique_number(fields.get("source_unit_price", []))
            amount = _unique_number(fields.get("source_amount", []))
            if quantity and price and amount:
                try:
                    expected = (Decimal(quantity) * Decimal(price)).quantize(
                        Decimal(".01"), rounding=ROUND_HALF_UP
                    )
                    if expected != Decimal(amount):
                        reasons.append("ROW_AMOUNT_MISMATCH")
                except InvalidOperation:
                    reasons.append("ROW_AMOUNT_MISMATCH")
            if not name and not code:
                continue
            line = dict(
                description=" ".join(filter(None, (code, name, spec))),
                item_code=code or None,
                item_name=name,
                specification=spec or None,
                quantity=quantity,
                unit=unit,
                source_unit_price=price,
                source_amount=amount,
            )
            # Only an independently located delivery-date cell supplies a row date.
            # No order-date fallback, propagation or inferred year is permitted.
            due = _text(fields.get("due_date", [])).strip()
            normalized_due = labeled_value("due_date", due)
            if normalized_due:
                line["due_date"] = normalized_due
            if reasons:
                line["review_reasons"] = reasons
            lines.append(line)
            originals = [w["original"] for w in band]
            row = dict(
                page=page.get("number", 1),
                ordinal=int(anchor["text"]),
                source_text=_text(band),
                bounds=list(_bounds(originals)),
            )
            for key in ("item_code", "quantity", "source_amount"):
                if line.get(key):
                    row[key] = line[key]
            for key in ("due_date", "work_order"):
                value = _text(fields.get(key, []))
                if value:
                    row[key] = value
            evidence.append(row)
        return dict(
            lines=lines,
            printed_rows=evidence,
            order_dates=list(_printed_order_dates(words, ordinal_header)),
            claimed_regions=[],
            unresolved_regions=[],
        )
    return None


def _geometric_totals(pages):
    """Read bare totals only under independently observed table columns."""
    for page in pages:
        rows = _rows(page)
        columns = None
        header_end = None
        index = 0
        while index < len(rows):
            header, _ = _header_at(rows, index)
            if header and header[0]:
                columns, count, _ = header
                header_end = max(
                    w["y"] + w["height"] for r in rows[index : index + count] for w in r
                )
                index += count
                continue
            row = rows[index]
            index += 1
            text = " ".join(w["text"] for w in row)
            if not columns or not re.match(
                r"^(?:全[单單]合[计計]|合[计計]|[总總][计計]|grand\s+total|order\s+total)",
                text,
                re.I,
            ):
                continue
            if re.search(r"本[页頁]|小[计計]|subtotal|手写|手寫|涂改|塗改", text, re.I):
                continue
            if len(pages) > 1 and not re.match(
                r"^(?:全[单單]合[计計]|grand\s+total|order\s+total)", text, re.I
            ):
                continue
            centers = [center for _, center in columns]
            edges = [(a + b) / 2 for a, b in zip(centers, centers[1:], strict=False)]
            grids = [
                g
                for g in page.get("table_grids", [])
                if len(g.get("x_edges", [])) == len(columns) + 1
                and len(g.get("y_edges", [])) >= 2
                and abs(g["y_edges"][0] - header_end) < max(w["height"] for w in row) * 8
                and g["y_edges"][0] <= min(w["y"] for w in row)
                and max(w["y"] + w["height"] for w in row) <= g["y_edges"][-1]
            ]
            outer = None
            if grids:
                grid = min(grids, key=lambda g: abs(g["y_edges"][0] - header_end))
                outer = grid["x_edges"]
                edges = outer[1:-1]
            fields = {}
            rejected = set()
            for word in row:
                center = word["x"] + word["width"] / 2
                slot = bisect_right(edges, center)
                kind = columns[slot][0]
                if outer and (word["x"] < outer[0] or word["x"] + word["width"] > outer[-1]):
                    rejected.add(kind)
                    continue
                # OCR boxes include a few background pixels. Permit only a small
                # measured overhang; a genuinely crossing token remains ambiguous.
                tolerance = min(word["width"] * 0.15, word["height"] * 0.5) if not outer else 0
                if (slot and word["x"] < edges[slot - 1] - tolerance) or (
                    slot < len(edges) and word["x"] + word["width"] > edges[slot] + tolerance
                ):
                    rejected.add(kind)
                    for boundary, edge in enumerate(edges):
                        if word["x"] < edge < word["x"] + word["width"]:
                            rejected.update((columns[boundary][0], columns[boundary + 1][0]))
                    continue
                fields.setdefault(kind, []).append(word)
            for kind, key in (
                ("quantity", "printed_total_quantity"),
                ("source_amount", "printed_total_amount"),
            ):
                if kind in rejected:
                    continue
                value = _text(fields.get(kind, [])).strip()
                if re.fullmatch(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?", value):
                    yield key, value.replace(",", "")


def printed_summary(rows, *, pages=None):
    """Read explicit document totals, never sum page subtotals or candidate rows."""
    observed = {
        "printed_total_quantity": set(),
        "printed_total_amount": set(),
        "printed_line_count": set(),
    }
    for key, value in _geometric_totals(pages or []):
        observed[key].add(value)
    number = r"(?<![0-9.,+\-−＋－])([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)(?![0-9.,])"
    for raw in rows:
        text = raw.strip()
        if re.match(r"(?:备注|備註|说明|說明|条款|條款|notes?)\s*[:：]", text, re.I):
            continue
        count = re.search(
            r"(?:明细行数|明細行數|明细笔数|line\s*count)\s*[:：]?\s*([1-9][0-9]{0,8})(?![0-9])",
            text,
            re.I,
        )
        if count:
            # Bound OCR integers before conversion; oversized source text is not evidence.
            observed["printed_line_count"].add(int(count[1]))
        if re.search(r"本[页頁]|小[计計]|subtotal|手写|手寫|涂改|塗改", text, re.I):
            continue
        if not re.match(
            r"(?:全[单單]合[计計]|(?:含[税稅]|价税|價稅|税前|稅前)?合[计計]|"
            r"[总總][计計]|訂購總數|订购总数|total\s*quantity|grand\s*total|order\s*total)",
            text,
            re.I,
        ):
            continue
        # Payment, tax adjustments and discounts are different printed facts.
        # They cannot supply the source order total, even on the same OCR line.
        text = re.split(
            r"(?:优惠|優惠|折扣|折讓|税额|稅額|应付|應付|实付|實付|已付|付款|"
            r"discount|payment|paid|tax\s+amount)\s*[:：]?",
            text,
            maxsplit=1,
            flags=re.I,
        )[0]
        patterns = {
            "printed_total_quantity": (
                number + r"\s*(?:件|个|只|pcs)\b",
                r"(?:合[计計]数量|合計數量|訂購總數|订购总数|total\s*quantity)\s*[:：]?\s*"
                + number,
            ),
            "printed_total_amount": (
                r"(?:CNY|RMB|人民币|人民幣|[¥￥])\s*[:：]?\s*" + number,
                number + r"\s*元",
                r"(?:合[计計]金额|合計金額|价税合计|價稅合計)\s*[:：]?\s*" + number,
            ),
        }
        for key, expressions in patterns.items():
            for expression in expressions:
                for match in re.finditer(expression, text, re.I):
                    if re.search(r"[+\-−＋－]\s*$", text[: match.start(1)]):
                        continue
                    observed[key].add(match[1].replace(",", ""))
    result = {}
    for key, values in observed.items():
        if values and len({Decimal(value) for value in values}) == 1:
            # Preserve one observed spelling, never invent a computed total.
            result[key] = sorted(values)[0]
    return result
