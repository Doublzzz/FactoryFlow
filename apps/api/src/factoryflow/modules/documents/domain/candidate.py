"""Conservative proposals, never business facts; raw OCR is stored separately."""

import re
from datetime import date

from factoryflow.kernel.quantity import confirm_quantity
from factoryflow.modules.documents.domain.chat_headers import labeled_value
from factoryflow.modules.documents.domain.ordinal_candidate import (
    _LABEL_MAP,
    _label,
    ordinal_table,
    printed_summary,
    printed_unit_value,
)
from factoryflow.modules.documents.domain.table_candidate import table_result

_META = re.compile(
    r"(?:\b(?:tel|fax|telephone|phone)\b|联系电话|联系人|地址|供应商|客户名称|"
    r"^备注|^说明|^合计|^总计|^小计|^以下空白)",
    re.I,
)
_HEADER = re.compile(
    r"(?<![A-Za-z0-9_\u4e00-\u9fff])(?:"
    r"(?P<number>客户订单号|采购订单号|订单编号|采购单号|採購單號|订单号|单号|"
    r"(?:Order|PO)\s*(?:No\.?|Number))"
    r"|(?P<dated>订单日期|訂單日期|下单日期|开单日期|采购日期|日期|Order\s+Date|Date)"
    r"|(?P<currency>币种|幣別|计价方式|Currency))"
    r"(?:\s*[:：]\s*|\s+)",
    re.I,
)
_NEXT_FIELD = re.compile(
    r"(?:^|[\s;,；，|])(?:[\u4e00-\u9fff]{2,12}|[A-Za-z][A-Za-z ]{0,30})\s*[:：]"
)
_ORDER_CODE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_./-]{0,98}[A-Za-z0-9])?")
_DATE_VALUE = re.compile(
    r"([0-9]{4})(?:([-/.])([0-9]{1,2})\2([0-9]{1,2})|年([0-9]{1,2})月([0-9]{1,2})日)"
)


_PRICE_UNIT = re.compile(
    r"(?:^|[\s;；|])(?:单价|金额)\s*[:：]\s*(?:含税|未税|不含税)?"
    r"(人民币|美元)元?\s*[（(]\s*([A-Za-z]{3})\s*[）)]\s*$"
)
_NOTE = re.compile(r"(?:^|[\s;；|])(?:备注|说明|Notes?)\s*[:：]", re.I)


def _currency_code(value):
    # A complete quantity-unit label can be the next field on the same OCR line.
    adjacent = re.fullmatch(r"(\S+(?:\s+[A-Za-z]{3})?)\s+((?:数量单位|數量單位).+)", value)
    if adjacent and printed_unit_value(adjacent[2]):
        value = adjacent[1]
    # OCR may join a Chinese name to its ISO code. Keep a separator between Latin codes.
    pair = re.fullmatch(
        r"(人民币|美元|RMB(?=\s))\s*([A-Za-z]{3})(?:[，,]\s*(?:含税|未税|不含税))?", value, re.I
    )
    if pair:
        name, code = labeled_value("currency", pair[1]), pair[2].upper()
        return name if name == code else "CONFLICT"
    return labeled_value("currency", value)


def _header_values(raw: str) -> tuple[list[str], list[str], list[str], bool]:
    headers = list(_HEADER.finditer(raw))
    metadata_fields = len(headers)
    numbers, dates, currencies = [], [], []
    if not _NOTE.search(raw) and (unit := _PRICE_UNIT.search(raw)):
        currencies.append(_currency_code(f"{unit[1]} {unit[2]}"))
        metadata_fields += 1
    for index, header in enumerate(headers):
        if _NOTE.search(raw[: header.start()]):
            continue
        if header["currency"] and re.search(
            r"(?:payment|settlement|invoice|付款|结算)\s+$", raw[: header.start()], re.I
        ):
            continue
        # A generic English Date is not a delivery/signature date suffix.
        if (
            header["dated"]
            and header["dated"].lower() == "date"
            and re.search(
                r"(?:delivery|shipping|signature|signed|due)\s+$", raw[: header.start()], re.I
            )
        ):
            continue
        end = headers[index + 1].start() if index + 1 < len(headers) else len(raw)
        value = raw[header.end() : end]
        following = _NEXT_FIELD.search(value)
        if following:
            value = value[: following.start()]
        value = value.strip()
        if index + 1 < len(headers) or following:
            value = value.rstrip(";,；，|").strip()
        if header["number"]:
            if _ORDER_CODE.fullmatch(value):
                numbers.append(value)
        elif header["currency"]:
            # Explicit currency may share a line with a complete table header.
            # Only known header tokens can terminate it; arbitrary prose cannot.
            tokens = value.split()
            if (
                re.search(r"[:：]", header[0])
                and len(tokens) >= 3
                and all(_label(token) in _LABEL_MAP for token in tokens[1:])
                and any(_LABEL_MAP[_label(token)] == "quantity" for token in tokens[1:])
            ):
                value = tokens[0]
            code = _currency_code(value)
            if header["currency"] == "计价方式" and not code:
                continue
            if (
                not code
                and not re.search(r"[:：]", header[0])
                and not re.fullmatch(r"[A-Za-z]{3}", value)
            ):
                # A whitespace-only label must be a complete currency field;
                # names such as "Currency converter 2 PCS" remain item text.
                metadata_fields -= 1
                continue
            # Keep unknown explicit values in the conflict set; do not silently
            # prefer one supported currency over a different observed value.
            if value:
                currencies.append(code or value.upper())
        else:
            matched = _DATE_VALUE.fullmatch(value)
            if matched:
                try:
                    dates.append(
                        date(
                            int(matched[1]),
                            int(matched[3] or matched[5]),
                            int(matched[4] or matched[6]),
                        ).isoformat()
                    )
                except ValueError:
                    pass
    return numbers, dates, currencies, bool(metadata_fields)


def propose(rows: list[str], *, pages: list[dict] | None = None, line_limit: int = 200) -> dict:
    candidate = {
        "order_number": "",
        "business_date": "",
        "currency": "",
        "lines": [],
        "warnings": [],
    }
    candidate.update(printed_summary(rows, pages=pages))
    numbers, dates, currencies = set(), set(), set()
    for raw in rows:
        row_numbers, row_dates, row_currencies, metadata = _header_values(raw)
        numbers.update(row_numbers)
        dates.update(row_dates)
        currencies.update(row_currencies)
        line = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", raw).strip()
        match = re.fullmatch(
            r"(.+?)\s+([+\-−＋－]?\s*[0-9]+(?:\s*[.,·．，。]\s*[0-9]+)?)"
            r"\s+([A-Za-z.\u4e00-\u9fff]{1,40})",
            line,
        )
        # Adapted from the legacy Parser's classify/filter + candidate eligibility:
        # free text needs a recognized unit; an explicit table column may still be unknown.
        if (
            match
            and not metadata
            and not _META.search(line)
            and confirm_quantity("1", match[3]).policy.mode != "UNKNOWN"
            and len(candidate["lines"]) < line_limit
        ):
            candidate["lines"].append(
                {
                    "description": match[1][:500],
                    "quantity": match[2],
                    "unit": match[3],
                    "source_unit_price": None,
                    "source_amount": None,
                }
            )
    candidate["order_number"] = next(iter(numbers)) if len(numbers) == 1 else ""
    candidate["currency"] = (
        next(iter(currencies)) if len(currencies) == 1 and currencies <= {"CNY", "USD"} else ""
    )
    if pages is not None:
        candidate["lines"] = []
        for number, page in enumerate(pages, start=1):
            result = ordinal_table(page, line_limit=line_limit)
            if result is None:
                result = table_result(page, line_limit=line_limit)
            else:
                dates.update(result["order_dates"])
            if result is not None and result.get("printed_rows"):
                candidate.setdefault("printed_rows", []).extend(result["printed_rows"])
            if result is None:
                lines = propose(page["rows"], line_limit=line_limit)["lines"]
            else:
                lines = result["lines"]
                if result["unresolved_regions"]:
                    candidate["warnings"].append(
                        {"code": "TABLE_COVERAGE_UNRESOLVED", "page": page.get("number", number)}
                    )
            candidate["lines"].extend(lines)
        candidate["lines"] = candidate["lines"][:line_limit]
    candidate["business_date"] = next(iter(dates)) if len(dates) == 1 else ""
    return candidate
