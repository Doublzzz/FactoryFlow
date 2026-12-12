"""Read explicit header rows for a chat card without changing immutable OCR evidence."""

import re
from datetime import date

from factoryflow.kernel.quantity import confirm_quantity

_LABELS = (
    ("customer_name", r"客户名称|客户名|Customer Name|Customer"),
    ("order_number", r"客户订单号|订单编号|订单号|Order No\.?|Order Number"),
    ("business_date", r"订单日期|下单日期|Order Date|Date"),
    ("due_date", r"交货日期|交期|交货期|送货日期|Delivery Date|Due Date"),
    ("currency", r"币种|Currency"),
)
_CJK = r"\u3400-\u9fff"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])[ \t]+(?=[{_CJK}])")
_DETAIL_COUNT = re.compile(r"(?:明细行数|明细总行数)[ \t]*[:：][ \t]*([0-9]{1,5})[ \t]*行?")
_PLAIN_DETAIL = re.compile(
    r"(.+?)[ \t]+([+\-−＋－]?[ \t]*[0-9]+(?:[ \t]*[.,·．，。][ \t]*[0-9]+)?)"
    r"[ \t]+([A-Za-z.\u4e00-\u9fff]{1,40})"
)
_NON_DETAIL = re.compile(
    r"^(?:订单|采购单|送货单|日期|交期|交货|标题|备注|注意|说明|地址|客户|供应商|联系人|"
    r"联系电话|电话|合计|总计|小计|金额|币种|税率|页码|第[0-9]+页|"
    r"Order\b|Date\b|Due\b|Delivery\b|Title\b|Note\b|Remark\b|"
    r"Contact\b|Tel\b|Fax\b|Total\b|Subtotal\b|Page\b)",
    re.I,
)
_PAGE_TOTAL = re.compile(
    r"(?:第[ \t]*[0-9]+[ \t]*页[ \t]*[/／]?[ \t]*共[ \t]*([0-9]+)[ \t]*页"
    r"|共[ \t]*([0-9]+)[ \t]*页|Page[ \t]+[0-9]+[ \t]+of[ \t]+([0-9]+))",
    re.I,
)


def chat_coverage_warnings(detail, candidate):
    """Only flag observed omissions, never infer a complete physical row count.

    Plain name/quantity/unit rows are a lower bound, used only when an unknown
    unit explains why the existing free-text parser skipped an observed row.
    Explicit table candidates can already include unknown units, so observed
    rows alone do not warn when those candidates cover the same row count.
    """
    warnings = list(detail.get("warnings") or [])

    def add(warning):
        if warning not in warnings:
            warnings.append(warning)

    for warning in candidate.get("warnings") or []:
        if warning.get("code") == "TABLE_COVERAGE_UNRESOLVED":
            add(dict(warning))
    pages = detail.get("pages") or []
    declared_counts = set()
    observed_rows = 0
    unknown_unit_observed = False
    missing_pages = detail.get("error_code") == "PDF_PAGE_LIMIT"
    for page in pages:
        rows = page.get("rows") or str(page.get("text") or "").splitlines()
        for raw in rows:
            row = _CJK_GAP.sub("", raw.strip())
            count = _DETAIL_COUNT.fullmatch(row)
            if count:
                declared_counts.add(int(count[1]))
                continue
            total = _PAGE_TOTAL.fullmatch(row)
            if total:
                missing_pages |= int(next(value for value in total.groups() if value)) > len(pages)
                continue
            # Colons and metadata make a row ambiguous; do not count it as detail.
            if re.search(r"[:：]", row) or _NON_DETAIL.search(row):
                continue
            match = _PLAIN_DETAIL.fullmatch(row)
            if not match or not re.search(r"[A-Za-z\u4e00-\u9fff]", match[1]):
                continue
            if match[3] in {"页", "年", "月", "日"}:
                continue
            observed_rows += 1
            unknown_unit_observed |= confirm_quantity("1", match[3]).policy.mode == "UNKNOWN"
    extracted = len(candidate.get("lines") or [])
    if declared_counts and declared_counts != {extracted}:
        add({"code": "CHAT_DETAIL_COUNT_MISMATCH"})
    if unknown_unit_observed and observed_rows > extracted:
        add({"code": "CHAT_DETAIL_ROW_OMITTED"})
    if missing_pages:
        add({"code": "CHAT_PAGE_COVERAGE_UNRESOLVED"})
    return warnings


def labeled_value(field, value):
    if field == "customer_name":
        return value if 0 < len(value) <= 180 and not re.search(r"[\t|｜：:]", value) else None
    if field == "order_number":
        return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", value) else None
    if field == "currency":
        return {"人民币": "CNY", "RMB": "CNY", "CNY": "CNY", "美元": "USD", "USD": "USD"}.get(
            value.upper()
        )
    # Only a complete, labelled calendar date. Never remove spacing or punctuation from quantities.
    compact = re.sub(r"[ \t]", "", value)
    found = re.fullmatch(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})", compact)
    if found:
        parts = found[1], found[3], found[4]
    else:
        chinese = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", compact)
        if not chinese:
            return None
        parts = chinese.groups()
    try:
        return date(*map(int, parts)).isoformat()
    except ValueError:
        return None


def chat_header_view(detail):
    fields = {}
    for page in detail.get("pages", []):
        for raw in page.get("rows", []):
            row = _CJK_GAP.sub("", raw.strip())
            for field, label in _LABELS:
                match = re.fullmatch(rf"(?:{label})[ \t]*[:：][ \t]*(.+)", row, re.I)
                if match:
                    fields.setdefault(field, set()).add(labeled_value(field, match[1].strip()))
                    break
    candidate = dict(detail.get("candidate") or {})
    for field, values in fields.items():
        if len(values) == 1 and None not in values and not candidate.get(field):
            candidate[field] = next(iter(values))
    return {**detail, "candidate": candidate, "warnings": chat_coverage_warnings(detail, candidate)}
