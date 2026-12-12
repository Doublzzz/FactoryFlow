"""Pure FF-authored review text. Questions are blockers, never authorization.

historical_units is indexed by item_code, falling back to description. Duplicate
numbers must be scoped by the caller to the selected customer's open orders.
due_date, when supplied, must be backed by an explicit delivery label or a human
answer; business_date is never delivery evidence. The caller owns answer state,
card binding, expiry, permissions and confirmation transactions.
"""

import hashlib
import json
import re
import unicodedata
from datetime import date

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.orders.application.dual_read import (
    page_coverage_complete,
    same_displayed_line,
    same_reading_field,
    table_coverage_resolved,
    valid_due_date,
)
from factoryflow.modules.orders.domain.order import source_decimal

_DUE = re.compile(
    r"(?:交货日期|交货期|交期|送货日期|Delivery\s+Date|Due\s+Date)"
    r"[ \t]*[:：][ \t]*([^\n\r;；|]+)",
    re.I,
)
_DATE = re.compile(r"([0-9]{4})[-/.年]([0-9]{1,2})[-/.月]([0-9]{1,2})日?")
_OCR_NUMBER = re.compile(
    r"[0-9][ \t]*[．，·。][ \t]*[0-9]|[0-9][ \t]+[.,][ \t]*[0-9]"
    r"|[0-9][.,][ \t]+[0-9]"
)


def _empty(value):
    return value is None or isinstance(value, str) and not value.strip()


def _display(value):
    """Quote every source value; render controls visibly rather than as layout."""
    if _empty(value):
        return "未填"
    rendered = json.dumps(str(value), ensure_ascii=False)
    return "".join(
        f"\\u{ord(char):04x}"
        if unicodedata.category(char).startswith("C") or char in "\u2028\u2029"
        else char
        for char in rendered
    )


def _unit_key(unit):
    if not isinstance(unit, str):
        return None
    return confirm_quantity("1", unit).policy.canonical_unit


def _quantity_prompt(index, row, comparison, fallback):
    from decimal import localcontext

    if comparison is None or not _empty(row.get("quantity")):
        return fallback
    proof = comparison.get("verified_printed_rows", {}).get(str(index))
    unit = row.get("unit") or comparison.get("local_references", {}).get(f"lines.{index}.unit")
    if proof is None or not isinstance(unit, str) or _unit_key(unit) is None:
        return fallback
    from factoryflow.modules.orders.application.printed_evidence import number

    amount, price = map(number, proof)
    if not _empty(row.get("source_unit_price")) and number(row["source_unit_price"]) != price:
        return fallback
    if not _empty(row.get("source_amount")) and number(row["source_amount"]) != amount:
        return fallback
    with localcontext() as context:
        context.prec = 160
        inferred = amount / price
        if inferred <= 0 or inferred != inferred.to_integral_value() or inferred * price != amount:
            return fallback
    # Keep familiar units unquoted; source controls remain visibly escaped like card fields.
    safe_unit = _display(unit)[1:-1]
    return (
        f"第 {index + 1} 行数量没读清，单上行金额 {amount:.2f}、"
        f"单价 {price}，对应 {inferred:.0f} {safe_unit}，对吗？"
    )


def card_closing(has_unresolved: bool) -> str:
    return (
        "请对照原单回答上面的问题，FF 会重新发明细给你确认。"
        if has_unresolved
        else "明细正确就回「确认这张」。有疑问再看原单，也可以直接指出要改哪一项。"
    )


def build_chat_card(
    *,
    extraction: dict,
    order: dict,
    customer_name: str | None,
    known_customer: bool,
    historical_units: dict[str, set[str]],
    duplicate_order_numbers: list[str],
    due_date: str | None = None,
    comparison: dict | None = None,
    corrected_fields: set[str] | None = None,
) -> dict:
    """Build deterministic text/questions/hash without modifying inputs or I/O."""
    questions = []
    lines = order.get("lines") or []
    has_line_dates = any("due_date" in line for line in lines)
    original_lines = ((comparison or {}).get("candidate") or {}).get("lines") or []
    same_source = {
        index
        for index, (current, source) in enumerate(zip(lines, original_lines, strict=False))
        if same_displayed_line(current, source)
    }

    def ask(code, field, prompt):
        if not any(q["code"] == code and q["field"] == field for q in questions):
            questions.append({"code": code, "field": field, "prompt": prompt})

    def display_field(path, value):
        if comparison is not None and _empty(value):
            reference = comparison.get("local_references", {}).get(path)
            if reference is not None:
                if int(path.split(".")[1]) in same_source:
                    return _display(reference) + "（仅本机读到）"
                return _display(value)
        suffix = ""
        if comparison is not None:
            source = comparison.get("sources", {}).get(path)
            if source:
                original = comparison.get("candidate") or {}
                record = original
                for part in path.split("."):
                    record = original
                    original = (
                        original[int(part)] if isinstance(original, list) else original.get(part)
                    )
                    if original is None:
                        break
                context = record if isinstance(record, dict) else {}
                if same_reading_field(path.split(".")[-1], value, original, context, context):
                    suffix = {"local": "（仅本机读到）", "agent": "（仅 Agent 读到）"}.get(
                        source, ""
                    )
        return _display(value) + suffix

    candidate = extraction.get("candidate") or {}
    source_lines = candidate.get("lines") or []
    pages = extraction.get("pages") or []
    if not known_customer:
        ask("NEW_CUSTOMER", "customer_id", f"请核对新客户 {_display(customer_name)} 的身份。")
    for field, value, title in (
        ("customer_id", order.get("customer_id"), "客户"),
        ("customer_name", customer_name, "客户名称"),
        ("order_number", order.get("order_number"), "客户单号"),
        ("business_date", order.get("business_date"), "订单日期"),
        ("currency", order.get("currency"), "币种"),
        ("lines", lines if lines else None, "订单明细"),
    ):
        if _empty(value):
            ask("REQUIRED_FIELD", field, f"请补充{title}。")
    if duplicate_order_numbers:
        numbers = "、".join(_display(n) for n in sorted(set(duplicate_order_numbers)))
        ask(
            "POSSIBLE_DUPLICATE",
            "order_number",
            f"同客户未交订单疑似重复：{numbers}。若确实是另一张，请回「是新订单」。",
        )
    if comparison is None and len(source_lines) != len(lines):
        ask(
            "SOURCE_LINE_COUNT", "lines", "当前明细行数与原件识别候选不一致，请逐页核对遗漏或重复。"
        )
    warnings = (candidate.get("warnings") or []) + (extraction.get("warnings") or [])
    page_coverage_missing = False
    if comparison is not None:
        page_coverage_missing = not page_coverage_complete(pages)
        if warnings and table_coverage_resolved(comparison, pages):
            warnings = [
                warning
                for warning in warnings
                if not isinstance(warning, dict)
                or warning.get("code") != "TABLE_COVERAGE_UNRESOLVED"
            ]
    if comparison is None and (
        extraction.get("status") != "ready"
        or not extraction.get("source_id")
        or not pages
        or not source_lines
        or warnings
        or page_coverage_missing
    ):
        ask("SOURCE_COVERAGE", "extraction", "原件识别或页面覆盖未能完整核实，请逐页核对全部明细。")
    if comparison is None and any(_OCR_NUMBER.search(str(page.get("text", ""))) for page in pages):
        ask(
            "OCR_NUMERIC_UNCERTAIN",
            "extraction.pages",
            "原件数字存在分隔符识别歧义，请核对数量和单价。",
        )

    if comparison is not None and due_date is None:
        due_date = (comparison.get("candidate") or {}).get("due_date")
    # Parse only an explicit delivery label, retaining its observed value.
    observed_due = {
        match[1].strip() for page in pages for match in _DUE.finditer(str(page.get("text", "")))
    }
    if comparison is None and not any(line.get("due_date") for line in lines):
        if len(observed_due) > 1:
            ask("DUE_DATE_UNCERTAIN", "due_date", "原件出现多个交期，请明确本单真实交期。")
        elif due_date is None and observed_due:
            due_date = next(iter(observed_due))
    if comparison is None and due_date is not None:
        matched = _DATE.fullmatch(due_date)
        try:
            if matched is None:
                raise ValueError
            date(*(int(part) for part in matched.groups()))
        except ValueError:
            ask("DUE_DATE_UNCERTAIN", "due_date", "交期无法可靠识别，请明确完整交货日期。")
    elif due_date is not None and not valid_due_date(due_date):
        ask("DUE_DATE_UNCERTAIN", "due_date", "整单交期无法可靠识别，请回「交期改成 YYYY-MM-DD」。")

    text = [
        "FactoryFlow 手机订单复述卡",
        f"客户：{display_field('customer_name', customer_name)}",
        f"客户单号：{display_field('order_number', order.get('order_number'))}",
        "交期：见各行明细" if has_line_dates else f"交期：{display_field('due_date', due_date)}",
        f"币种：{display_field('currency', order.get('currency'))}",
        f"明细：{len(lines)} 行",
    ]
    if comparison is not None:
        text.insert(3, f"订单日期：{display_field('business_date', order.get('business_date'))}")
    for index, line in enumerate(lines):
        field = f"lines.{index}"
        row_evidence = comparison if index in same_source else None
        source = source_lines[index] if index < len(source_lines) else {}
        quantity, unit = line.get("quantity"), line.get("unit")
        if not any(not _empty(line.get(k)) for k in ("item_code", "item_name", "description")):
            ask("REQUIRED_FIELD", f"{field}.description", f"请补充第 {index + 1} 行料号或名称。")
        for record in (source, line) if comparison is None else (line,):
            if "quantity" in record and not (
                record is source and f"{field}.quantity" in (corrected_fields or set())
            ):
                try:
                    confirm_quantity(record.get("quantity"), record.get("unit"))
                except QuantityError:
                    ask(
                        "QUANTITY_UNCERTAIN",
                        f"{field}.quantity",
                        _quantity_prompt(
                            index,
                            line,
                            row_evidence,
                            f"第 {index + 1} 行数量或单位精度不确定，请对照原件核对。",
                        ),
                    )
            price = record.get("source_unit_price")
            if not _empty(price) and not (
                record is source and f"{field}.source_unit_price" in (corrected_fields or set())
            ):
                try:
                    source_decimal(price, f"{field}.source_unit_price")
                except BusinessError:
                    ask(
                        "PRICE_UNCERTAIN",
                        f"{field}.source_unit_price",
                        f"第 {index + 1} 行源单价不确定，请对照原件核对。",
                    )
        if "quantity" not in line:
            ask(
                "QUANTITY_UNCERTAIN",
                f"{field}.quantity",
                _quantity_prompt(index, line, row_evidence, f"请补充第 {index + 1} 行数量。"),
            )
        unit_key = _unit_key(unit)
        if comparison is None and unit_key is None:
            ask(
                "UNIT_UNKNOWN",
                f"{field}.unit",
                f"第 {index + 1} 行单位 {_display(unit)} 不明，请明确原件单位。",
            )
        key = line.get("item_code") or line.get("description")
        previous = historical_units.get(key, set())
        if (
            comparison is None
            and previous
            and any((_unit_key(old) or old) != (unit_key or unit) for old in previous)
        ):
            old_units = "、".join(_display(old) for old in sorted(previous))
            ask(
                "UNIT_HISTORY_CONFLICT",
                f"{field}.unit",
                f"第 {index + 1} 行单位 {_display(unit)} 与历史单位 {old_units} 不同，"
                "请核对；不自动换算。",
            )
        values = [
            ("料号", line.get("item_code")),
            ("名称", line.get("item_name")),
            ("规格", line.get("specification")),
            ("描述", line.get("description")),
            ("数量", quantity),
            ("单位", unit),
            ("源单价", line.get("source_unit_price")),
        ]
        if line.get("due_date") is not None and not valid_due_date(line["due_date"]):
            ask(
                "DUE_DATE_UNCERTAIN",
                f"{field}.due_date",
                f"第 {index + 1} 行交期 {_display(line['due_date'])} 无法可靠识别，"
                "请回「交期改成 YYYY-MM-DD」或明确清空该行交期。",
            )
        # The legacy representation stays byte-for-byte unchanged without comparison.
        keys = (
            "item_code",
            "item_name",
            "specification",
            "description",
            "quantity",
            "unit",
            "source_unit_price",
        )
        if comparison is not None and not _empty(line.get("source_amount")):
            keys += ("source_amount",)
            values.append(("源金额", line.get("source_amount")))
        # Undated legacy cards retain exactly their previous text and digest.
        if has_line_dates:
            keys += ("due_date",)
            values.append(("交期", line.get("due_date")))
        text.append(
            f"{index + 1}. "
            + "；".join(
                f"{title}：{display_field(f'{field}.{key}', value)}"
                for key, (title, value) in zip(keys, values, strict=True)
            )
        )
    if comparison is not None:
        from factoryflow.modules.orders.application.printed_evidence import (
            printed_questions,
            totals,
        )

        for question in comparison.get("questions", []):
            if question["code"] not in {
                "PRINTED_ROW_STRUCTURE",
                "PRINTED_TOTAL_MISMATCH",
                "PRINTED_ROW_AMOUNT_MISMATCH",
                "PRINTED_EVIDENCE_CONFLICT",
            }:
                ask(question["code"], question["field"], question["prompt"])
        for question in printed_questions(order, comparison.get("printed_evidence", {})):
            ask(question["code"], question["field"], question["prompt"])
        quantity, amount = totals(lines)
        if amount is not None:
            amount_text = format(amount, ".2f")
        elif quantity is None:
            amount_text = "数量未完整，未能计算"
        elif any(_empty(line.get("source_unit_price")) for line in lines):
            amount_text = "未印价，未能计算"
        else:
            amount_text = "未能计算"
        text.append(
            f"明细合计：数量 {quantity if quantity is not None else '未能计算'}；"
            f"金额 {amount_text}。"
        )
        notes = list(comparison.get("notes", []))
        if warnings or page_coverage_missing:
            notes.append("本机页面覆盖或识别存在提示，请需要时对照原单。")
        if notes:
            text.append("本机参考：")
            text.extend(notes)
    text.append("需要你确认的问题：")
    text.extend(f"{i}. {q['prompt']}" for i, q in enumerate(questions, 1))
    if not questions:
        text.append("无")
    text.append(card_closing(bool(questions)))
    rendered = "\n".join(text)
    return {
        "text": rendered,
        "questions": questions,
        "sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
    }
