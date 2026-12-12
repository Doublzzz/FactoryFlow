"""Apply a field choice to the review draft while retaining both original readings."""

import re
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.orders.application.dual_read import canonical_read_value, valid_due_date

_TITLES = {
    "customer_name": "客户(?:名称)?",
    "order_number": "(?:客户)?单号|订单号",
    "business_date": "订单日期",
    "due_date": "交期|交货日期",
    "currency": "币种",
    "item_code": "料号",
    "item_name": "名称|品名",
    "specification": "规格",
    "description": "描述",
    "quantity": "数量",
    "unit": "单位",
    "source_unit_price": "(?:源)?单价",
    "source_amount": "(?:源)?金额",
}


def resolves_question(code: str, answer: str) -> bool:
    """A refusal or explicit uncertainty cannot settle a question on a review card."""
    if re.search(
        r"不知道|不确定|不清楚|看不清|没看清|取消|别录|不要录|先等等|"
        r"\b(?:unknown|unsure|cancel|not sure)\b",
        answer,
        re.I,
    ):
        return False
    if code == "POSSIBLE_DUPLICATE":
        clean = answer.strip(" \t。.!！").casefold()
        return clean in {"新订单", "是新订单", "是另一张新订单", "new order"}
    return True


def same_read_value(field, left, right):
    if field in {"quantity", "source_unit_price", "source_amount"}:
        numeric = r"[0-9]+(?:\.[0-9]+)?"
        if all(
            isinstance(v, str) and len(v) <= 64 and re.fullmatch(numeric, v) for v in (left, right)
        ):
            return Decimal(left) == Decimal(right)
    return canonical_read_value(field, left) == canonical_read_value(field, right)


def _chosen_value(path, pair, reply):
    field = path.rsplit(".", 1)[-1]
    text = reply.strip()
    if not resolves_question("READING_CONFLICT", text):
        raise BusinessError("CHAT_READING_ANSWER_MISMATCH", 409)
    side = {"采用本机": "local", "采用agent": "agent"}.get("".join(text.split()).casefold())
    if side:
        return canonical_read_value(field, pair[side])
    # A named field or a bare alternative is unambiguous. Never infer from a number
    # embedded in a longer reply, a negation, or a reply about another field.
    label = _TITLES[field]
    value = re.sub(rf"^(?:{label})\s*(?:是|为|改为|改成|[:：=])\s*", "", text).strip()
    numeric = field in {"quantity", "source_unit_price", "source_amount"}
    if numeric:
        value = re.sub(r"^(?:用|选)\s*", "", value)
    for observed in pair.values():
        if same_read_value(field, value, observed):
            return canonical_read_value(field, observed)
    corrected = re.fullmatch(r"最终值\s*[：:=]\s*(.+)", text)
    if corrected and corrected[1].strip():
        return canonical_read_value(field, corrected[1].strip())
    if numeric and len(value) <= 64 and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return value
    if field == "due_date" and value and valid_due_date(value):
        return canonical_read_value(field, value)
    raise BusinessError("CHAT_READING_ANSWER_MISMATCH", 409)


def _field(record, path):
    if not path.startswith("lines."):
        return record, path
    _, index, field = path.split(".")
    lines = record.get("lines")
    if not isinstance(lines, list) or int(index) >= len(lines):
        return None, field
    return lines[int(index)], field


def unchanged_choices(previous, comparison, edits, answers):
    """Fresh edits reopen a resolved question. Never move an answer onto a different row."""
    retained = []
    for answer in answers:
        if answer["code"] != "READING_CONFLICT":
            continue
        path = answer["field"]
        row, field = _field(edits, path)
        if path.startswith("lines.") and "lines" in edits:
            old, _ = _field(previous["order"], path)
            if row is None or len(edits["lines"]) != len(previous["order"]["lines"]):
                continue
            identity = ("item_code", "item_name", "specification", "description")
            if any(k in row and row[k] != old.get(k) for k in identity):
                continue
        if row is not None and field in row:
            selected = _chosen_value(path, comparison["conflicts"][path], answer["answer"])
            if not same_read_value(field, row[field], selected):
                continue
        retained.append(answer)
    return retained


def apply_reading_answers(comparison, order_input, edits, answers):
    """Resolve the displayed draft value. Reject vague answers and contradictory edits."""
    selections = {}
    for answer in answers:
        if answer["code"] != "READING_CONFLICT":
            continue
        path = answer["field"]
        pair = comparison["conflicts"].get(path)
        if pair is None:
            raise BusinessError("CHAT_READING_ANSWER_MISMATCH", 409)
        value = _chosen_value(path, pair, answer["answer"])
        target, field = _field(order_input, path)
        edit_row, _ = _field(edits, path)
        if target is None or (
            edit_row is not None
            and field in edit_row
            and not same_read_value(field, edit_row[field], value)
        ):
            raise BusinessError("CHAT_READING_ANSWER_MISMATCH", 409)
        target[field] = value
        selections[path] = value
    for path, value in selections.items():
        if not path.endswith(".description"):
            continue
        target, _ = _field(order_input, path)
        keys = ("item_code", "item_name", "specification")
        structured = " ".join(target[k] for k in keys if target.get(k))
        if structured and structured != value:
            if any(path.rsplit(".", 1)[0] + "." + key in selections for key in keys):
                raise BusinessError("CHAT_READING_ANSWER_MISMATCH", 409)
            # In mixed free-text/structured readings preserve the chosen free text.
            for key in keys:
                target.pop(key, None)
