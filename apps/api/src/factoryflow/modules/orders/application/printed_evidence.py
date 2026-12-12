"""Printed document evidence checks, independent of OCR/agent row-count differences."""

import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from itertools import product

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.documents.public import labeled_value
from factoryflow.modules.orders.domain.order import source_decimal


def number(value):
    try:
        return Decimal(source_decimal(value, "printed_evidence")) if value is not None else None
    except BusinessError, TypeError, ValueError:
        return None


def line_amount(quantity, price):
    with localcontext() as context:
        context.prec = 160
        return (quantity * price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def exact_sum(values):
    with localcontext() as context:
        context.prec = 160
        return sum(values, Decimal(0))


def totals(lines):
    quantities = [number(row.get("quantity")) for row in lines]
    amounts = []
    for row, quantity in zip(lines, quantities, strict=True):
        price = number(row.get("source_unit_price"))
        amounts.append(
            line_amount(quantity, price) if quantity is not None and price is not None else None
        )
    return (
        exact_sum(quantities) if quantities and all(q is not None for q in quantities) else None,
        exact_sum(amounts) if amounts and all(a is not None for a in amounts) else None,
    )


def _printed_value(reading, field):
    value = reading[field]
    if field == "printed_line_count" or not isinstance(value, str):
        return value
    annotated = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([^\d\s]+)", value.strip())
    if not annotated:
        return value
    digits, unit = annotated.groups()
    if field == "printed_total_amount":
        currency = labeled_value("currency", "人民币" if unit == "元" else unit)
        if currency and currency == labeled_value("currency", reading.get("currency") or ""):
            return digits
    else:
        units = {
            confirm_quantity("0", row.get("unit")).policy.canonical_unit
            for row in reading.get("lines") or []
        }
        expected = confirm_quantity("0", unit).policy.canonical_unit
        if expected and units == {expected}:
            return digits
    return value


def evidence_from(local, agent):
    """Keep independently disagreeing observations; never silently pick a printed total."""
    result = {}
    for key in (
        "printed_total_quantity",
        "printed_total_amount",
        "printed_line_count",
    ):
        values = [
            _printed_value(reading, key)
            for reading in (agent, local)
            if reading.get(key) is not None
        ]
        if values:
            result[key] = values[0]
            if any(
                value != values[0]
                and not (
                    key in ("printed_total_quantity", "printed_total_amount")
                    and number(value) is not None
                    and number(value) == number(values[0])
                )
                for value in values[1:]
            ):
                result.setdefault("disagreements", []).append(key)
    result["row_observations"] = [
        reading["printed_rows"] for reading in (agent, local) if reading.get("printed_rows")
    ]
    return result


def row_amount(evidence, index, line):
    amounts = set()
    for rows in evidence.get("row_observations", [evidence.get("printed_rows") or []]):
        matching = [r for r in rows if r.get("ordinal") == index + 1]
        if not matching and line.get("item_code"):
            matching = [r for r in rows if r.get("item_code") == line["item_code"]]
        if len(matching) == 1:
            value = number(matching[0].get("source_amount"))
            if value is not None:
                amounts.add(value)
    return next(iter(amounts)) if len(amounts) == 1 else None


def resolve_numbers(candidate, conflicts, evidence):
    """Only a unique interpretation among observed alternatives settles a cell."""
    paths = [
        path
        for path in conflicts
        if path.startswith("lines.")
        and path.rsplit(".", 1)[1] in ("quantity", "source_unit_price", "source_amount")
    ]
    # Bound work for an arbitrary document. Ambiguity stays visible beyond this cap.
    if not paths or len(paths) > 12 or evidence.get("disagreements"):
        return set()
    options = [list(dict.fromkeys(conflicts[path].values())) for path in paths]
    solutions = []
    from copy import deepcopy

    for values in product(*options):
        trial = deepcopy(candidate["lines"])
        for path, value in zip(paths, values, strict=True):
            _, index, field = path.split(".")
            trial[int(index)][field] = value
        try:
            for row in trial:
                confirm_quantity(row.get("quantity"), row.get("unit"))
        except QuantityError:
            continue
        checks = []
        quantity, amount = totals(trial)
        for key, calculated in (
            ("printed_total_quantity", quantity),
            ("printed_total_amount", amount),
        ):
            observed = number(evidence.get(key))
            if observed is not None and calculated is not None:
                checks.append(calculated == observed)
        for i, row in enumerate(trial):
            observed = row_amount(evidence, i, row)
            if observed is None:
                # An undisputed line amount is also an independently read printed cell.
                if f"lines.{i}.source_amount" not in conflicts:
                    observed = number(row.get("source_amount"))
            q, p = number(row.get("quantity")), number(row.get("source_unit_price"))
            source_amount = number(row.get("source_amount"))
            if observed is not None and q is not None and p is not None:
                checks.append(line_amount(q, p) == observed)
            if source_amount is not None:
                if observed is not None:
                    checks.append(source_amount == observed)
                if q is not None and p is not None:
                    checks.append(line_amount(q, p) == source_amount)
        if checks and all(checks):
            solutions.append(values)
    resolved = set()
    for position, path in enumerate(paths):
        values = {number(solution[position]) for solution in solutions}
        if len(values) == 1 and None not in values:
            _, index, field = path.split(".")
            candidate["lines"][int(index)][field] = solutions[0][position]
            resolved.add(path)
    return resolved


def printed_questions(candidate, evidence):
    lines = candidate.get("lines") or []
    questions = []

    def ask(code, field, prompt):
        questions.append(dict(code=code, field=field, prompt=prompt))

    for key in evidence.get("disagreements", []):
        ask("PRINTED_EVIDENCE_CONFLICT", key, f"原单印出数据 {key} 两方读数不同，请核对这一项。")
    count = evidence.get("printed_line_count")
    count_prompt = None
    if isinstance(count, int) and not isinstance(count, bool) and count > 0 and count != len(lines):
        count_prompt = f"原单印出 {count} 行，当前 {len(lines)} 行；请按原单补齐、拆分或去重。"
    observations = evidence.get("row_observations", [evidence.get("printed_rows") or []])
    for rows in observations:
        ordinals = [r["ordinal"] for r in rows if isinstance(r.get("ordinal"), int)]
        if ordinals:
            expected = max(ordinals)
            # A partial observation cannot prove there are no later original rows.
            if expected > len(lines) and count_prompt is None:
                count_prompt = (
                    f"原单印到第 {expected} 行，当前仅 {len(lines)} 行，请保留原单各笔明细。"
                )
        # Different reading text/quantity alone proves no structural error.
        # Multiple printed deliveries/work orders/amounts for the same item do:
        # each independently observed original row must remain a separate draft row.
        codes = dict.fromkeys(r["item_code"] for r in rows if r.get("item_code"))
        for code in codes:
            group = [r for r in rows if r.get("item_code") == code]
            reason = next(
                (
                    title
                    for key, title in (
                        ("due_date", "交期"),
                        ("work_order", "制令号"),
                        ("source_amount", "行金额"),
                    )
                    if len({r[key] for r in group if r.get(key) is not None}) > 1
                ),
                None,
            )
            current = [i + 1 for i, line in enumerate(lines) if line.get("item_code") == code]
            if reason and current and len(current) < len(group):
                original = "、".join(str(r.get("ordinal", "未印序号")) for r in group)
                draft = "、".join(map(str, current))
                ask(
                    "PRINTED_ROW_STRUCTURE",
                    f"lines.{current[0] - 1}.structure",
                    f"原单第 {original} 行的{reason}分笔，"
                    f"当前第 {draft} 行未保留这些分笔，请拆分。",
                )
    if count_prompt and not any(q["code"] == "PRINTED_ROW_STRUCTURE" for q in questions):
        ask("PRINTED_ROW_STRUCTURE", "lines", count_prompt)
    quantity, amount = totals(lines)
    for key, value, title in (
        ("printed_total_quantity", quantity, "数量"),
        ("printed_total_amount", amount, "金额"),
    ):
        printed = number(evidence.get(key))
        if printed is not None and value is not None and value != printed:
            suspicious = [
                str(i + 1)
                for i, row in enumerate(lines)
                if (
                    number(row.get("quantity")) is None
                    or (
                        row_amount(evidence, i, row) is not None
                        and totals([row])[1] != row_amount(evidence, i, row)
                    )
                )
            ]
            location = "第 " + "、".join(suspicious) + " 行" if suspicious else "明细"
            ask(
                "PRINTED_TOTAL_MISMATCH",
                "lines",
                f"{location}{title}合计 {value if value is not None else '未能计算'} "
                f"与原单 {printed} 不同，请更正相关明细。",
            )
    for i, row in enumerate(lines):
        q, p = number(row.get("quantity")), number(row.get("source_unit_price"))
        observed = row_amount(evidence, i, row)
        if observed is None:
            observed = number(row.get("source_amount"))
        if (
            q is not None
            and p is not None
            and observed is not None
            and line_amount(q, p) != observed
        ):
            ask(
                "PRINTED_ROW_AMOUNT_MISMATCH",
                f"lines.{i}.source_amount",
                f"第 {i + 1} 行数量×单价与原单行金额 {observed} 不同，请核对这一行。",
            )
    return questions
