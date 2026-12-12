"""Pure comparison of two readings; values remain proposals until human confirmation."""

import json
import re
import unicodedata
from collections import Counter
from copy import deepcopy
from datetime import date
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.documents.public import labeled_value
from factoryflow.modules.orders.domain.order import source_decimal

_HEADERS = ("customer_name", "order_number", "business_date", "due_date", "currency")
_LINE_FIELDS = (
    "due_date",
    "item_code",
    "item_name",
    "specification",
    "description",
    "quantity",
    "unit",
    "source_unit_price",
    "source_amount",
)
_IDENTITY = ("item_code", "item_name", "specification", "description")
_HORIZONTAL = r"[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]*"
_ITEM_CODE_DASH = re.compile(rf"(?<=[A-Za-z0-9]){_HORIZONTAL}[-一－—–]{_HORIZONTAL}(?=[A-Za-z0-9])")


def canonical_item_code(value):
    """Only OCR dashes between ASCII letters/digits; never fold case or other text."""
    if not isinstance(value, str):
        return value
    return _ITEM_CODE_DASH.sub("-", value)


def _empty(value):
    return value is None or isinstance(value, str) and not value.strip()


def _text(value):
    return " ".join(str(value).split()) if not _empty(value) else ""


def _display(value):
    rendered = json.dumps(value, ensure_ascii=False, default=str)
    return "".join(
        f"\\u{ord(c):04x}" if unicodedata.category(c).startswith("C") or c in "\u2028\u2029" else c
        for c in rendered
    )


def _identity(line):
    structured = " ".join(
        _text(canonical_item_code(line.get(k)) if k == "item_code" else line.get(k))
        for k in _IDENTITY[:3]
        if not _empty(line.get(k))
    )
    return structured or _text(line.get("description"))


def _numeric(value, field, line):
    try:
        if field == "quantity":
            return confirm_quantity(value, line.get("unit")).value
        source_decimal(value, field)
        return Decimal(value)
    except QuantityError, BusinessError, TypeError, ValueError:
        return None


def canonical_read_value(field, value):
    """Normalize explicit calendar/currency values; preserve unsupported observations."""
    if field in ("business_date", "due_date", "currency") and isinstance(value, str):
        return labeled_value(field, value.strip()) or value
    return value


def valid_due_date(value):
    if value is None:
        return True
    value = canonical_read_value("due_date", value)
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def same_reading_field(field, left, right, local, agent):
    if field == "item_code":
        return (
            isinstance(left, str)
            and isinstance(right, str)
            and (canonical_item_code(left).strip() == canonical_item_code(right).strip())
        )
    if field in ("business_date", "due_date", "currency"):
        return canonical_read_value(field, left) == canonical_read_value(field, right)
    if field in ("quantity", "source_unit_price", "source_amount"):
        a, b = _numeric(left, field, local), _numeric(right, field, agent)
        return a is not None and b is not None and a == b
    if field == "unit":
        try:
            a = confirm_quantity("1", left).policy.canonical_unit
            b = confirm_quantity("1", right).policy.canonical_unit
            return a is not None and b is not None and a == b or _text(left) == _text(right)
        except QuantityError:
            return False
    return isinstance(left, str) and isinstance(right, str) and left.strip() == right.strip()


def _name_identity(line):
    return " ".join(
        _text(line.get(k)) for k in ("item_name", "specification") if not _empty(line.get(k))
    )


def _number_identity(line):
    value = _numeric(line.get("quantity"), "quantity", line)
    try:
        unit = confirm_quantity("1", line.get("unit")).policy.canonical_unit
    except QuantityError:
        return None
    return (value, unit) if value is not None and unit is not None else None


def _same_line(left, right):
    if not _identity(left) or _identity(left) != _identity(right):
        return False
    return all(
        _empty(left.get(field))
        and _empty(right.get(field))
        or same_reading_field(field, left.get(field), right.get(field), left, right)
        for field in _LINE_FIELDS
        if field not in _IDENTITY
    )


def _field_label(path):
    names = {
        "customer_name": "客户名称",
        "order_number": "客户单号",
        "business_date": "订单日期",
        "due_date": "交期",
        "currency": "币种",
        "item_code": "料号",
        "item_name": "名称",
        "specification": "规格",
        "description": "描述",
        "quantity": "数量",
        "unit": "单位",
        "source_unit_price": "单价",
        "source_amount": "金额",
    }
    parts = path.split(".")
    title = names.get(parts[-1], "读数")
    return f"第 {int(parts[1]) + 1} 行{title}" if len(parts) == 3 else title


def _align(local, agent):
    """Unique literal identities first; position only for unambiguous equal-size remnants."""
    matches = {}
    remaining = set(range(len(agent)))
    for key in (
        lambda row: _text(canonical_item_code(row.get("item_code"))),
        _identity,
        _name_identity,
        lambda row: (
            (_identity(row), canonical_read_value("due_date", row["due_date"]))
            if _identity(row) and row.get("due_date")
            else None
        ),
        _number_identity,
    ):
        for i, row in enumerate(local):
            if i in matches:
                continue
            identity = key(row)
            if not identity:
                continue
            left = [n for n, item in enumerate(local) if n not in matches and key(item) == identity]
            right = [n for n in remaining if key(agent[n]) == identity]
            if len(left) == len(right) == 1:
                matches[i] = right[0]
                remaining.remove(right[0])
    # Repeated indistinguishable rows can pair in observed order: every paired
    # business value agrees, so this does not manufacture conflict ownership.
    for i, row in enumerate(local):
        if i in matches:
            continue
        equal_rows = [j for j in sorted(remaining) if _same_line(row, agent[j])]
        if equal_rows:
            matches[i] = equal_rows[0]
            remaining.remove(equal_rows[0])
    unmatched = [i for i in range(len(local)) if i not in matches]
    if len(local) == len(agent):
        # Same-size rows retain their observed positions when no identity moved;
        # a single unmatched pair is also unambiguous after other identities match.
        if len(unmatched) == 1:
            for i, j in zip(unmatched, sorted(remaining), strict=True):
                matches[i] = j
            remaining.clear()
    return matches, sorted(remaining)


def evidence_line_identity(row):
    code = canonical_item_code(row.get("item_code"))
    if code:
        return ("code", code)
    name, spec = _text(row.get("item_name")), _text(row.get("specification"))
    return ("name", name, spec) if name and spec else None


def same_displayed_line(current, original):
    identity = evidence_line_identity(current)
    if identity or evidence_line_identity(original):
        return identity == evidence_line_identity(original)
    # A legacy free-text line can still show its unchanged local unit as a reference.
    literal = _identity(current)
    return bool(literal) and literal == _identity(original)


def _marked_evidence(value):
    text = json.dumps(value, ensure_ascii=False).lower()
    return any(token in text for token in ("handwrit", "alter", "correction", "手写", "涂改"))


def _verified_row(left, right, observations, identity, blocked):
    """A unique aligned row and consistent independent printed amount, not a derived total."""
    from factoryflow.modules.orders.application.printed_evidence import number

    if blocked or not observations:
        return None
    if any(_marked_evidence(row) for row in (left, right, *observations)):
        return None
    if any(
        observation.get("item_code")
        and canonical_item_code(observation["item_code"])
        != canonical_item_code(right.get("item_code"))
        for observation in observations
    ):
        return None
    if identity[0] == "name" and any(r.get("item_code") for r in observations):
        return None
    amounts = {
        number(r["source_amount"]) for r in observations if not _empty(r.get("source_amount"))
    }
    if len(amounts) != 1 or None in amounts:
        return None
    amount = next(iter(amounts))
    if any(
        not _empty(r.get("source_amount")) and number(r["source_amount"]) != amount
        for r in (left, right)
    ):
        return None
    prices = {
        number(r["source_unit_price"])
        for r in (left, right)
        if not _empty(r.get("source_unit_price"))
    }
    if len(prices) != 1 or None in prices:
        return None
    price = next(iter(prices))
    return (amount, price) if price > 0 else None


def _complete_local_fields(candidate, local, agent, reverse, evidence, warnings, notes):
    from factoryflow.modules.orders.application.printed_evidence import line_amount, number

    counts = [Counter(evidence_line_identity(row) for row in rows) for rows in (local, agent)]
    blocked = bool(evidence.get("disagreements")) or _marked_evidence(warnings)
    observations = {}
    for rows in evidence.get("row_observations", []):
        for row in rows:
            observations.setdefault(row.get("ordinal"), []).append(row)
    references, verified = {}, {}
    for index, right in enumerate(agent):
        if index not in reverse:
            continue
        left = local[reverse[index]]
        if _empty(right.get("unit")) and not _empty(left.get("unit")):
            references[f"lines.{index}.unit"] = left["unit"]
        identity = evidence_line_identity(right)
        if not identity or identity != evidence_line_identity(left):
            continue
        if any(count[identity] != 1 for count in counts):
            continue
        proof = _verified_row(left, right, observations.get(index + 1, []), identity, blocked)
        if proof is None:
            continue
        verified[str(index)] = tuple(str(value) for value in proof)
        amount, price = proof
        quantity = number(left.get("quantity"))
        if (
            left.get("review_reasons")
            or right.get("review_reasons")
            or quantity is None
            or quantity <= 0
            or _numeric(left.get("quantity"), "quantity", left) is None
            or line_amount(quantity, price) != amount
        ):
            continue
        if not _empty(right.get("quantity")) and number(right["quantity"]) != quantity:
            continue
        if not _empty(right.get("unit")) and not same_reading_field(
            "unit", left.get("unit"), right["unit"], left, right
        ):
            continue
        row = candidate["lines"][index]
        adopted = []
        for field in ("quantity", "unit"):
            if _empty(row.get(field)) and not _empty(left.get(field)):
                row[field] = left[field]
                adopted.append(field)
        if adopted and _empty(row.get("source_unit_price")):
            row["source_unit_price"] = left.get("source_unit_price")
        for field in adopted:
            notes.append(
                f"{_field_label(f'lines.{index}.{field}')}按原单行金额核对，"
                f"采用本机读数 {_display(left[field])}。"
            )
    return references, verified


def compare_readings(
    extraction: dict, agent_reading: dict, *, require_single_source: bool = False
) -> dict:
    """Agent-first draft; raw observations are immutable and OCR is reference only."""
    from factoryflow.modules.orders.application.printed_evidence import (
        evidence_from,
        printed_questions,
        resolve_numbers,
    )

    local, agent = deepcopy(extraction.get("candidate") or {}), deepcopy(agent_reading)
    candidate = deepcopy(local)
    candidate.update(deepcopy(agent))
    candidate["lines"] = deepcopy(agent.get("lines") or [])
    sources, conflicts, notes = {}, {}, []
    for field in _HEADERS:
        a, b = local.get(field), agent.get(field)
        if _empty(b) and not _empty(a):
            candidate[field] = deepcopy(a)
            sources[field] = "local"
        elif _empty(a) and not _empty(b):
            sources[field] = "agent"
        elif not (_empty(a) and _empty(b)) and not same_reading_field(field, a, b, local, agent):
            conflicts[field] = {"local": a, "agent": b}
            notes.append(f"{_field_label(field)}本机读 {_display(a)}，采用 Agent {_display(b)}。")
    for field in ("business_date", "due_date", "currency"):
        if field in candidate:
            candidate[field] = canonical_read_value(field, candidate[field])
    local_lines, agent_lines = local.get("lines") or [], agent.get("lines") or []
    matched, _ = _align(local_lines, agent_lines)
    reverse = {j: i for i, j in matched.items()}
    if len(local_lines) != len(agent_lines):
        notes.append(f"本机 {len(local_lines)} 行，Agent {len(agent_lines)} 行；采用 Agent 明细。")
    for i, row in enumerate(local_lines):
        if i in matched:
            continue
        fields = [
            f"{_field_label(field)} {_display(row[field])}"
            for field in _LINE_FIELDS
            if not _empty(row.get(field))
            and not (
                field == "description" and any(not _empty(row.get(key)) for key in _IDENTITY[:3])
            )
        ]
        notes.append(f"本机第 {i + 1} 行未匹配到对应明细，仅参考：" + "；".join(fields))
    for i, right in enumerate(agent_lines):
        left = local_lines[reverse[i]] if i in reverse else {}
        for field in _LINE_FIELDS:
            a, b = left.get(field), right.get(field)
            path = f"lines.{i}.{field}"
            if _empty(a) and _empty(b):
                continue
            if field == "description" and (
                (_empty(b) and _text(a) == _identity(right))
                or (_empty(a) and _text(b) == _identity(left))
            ):
                # The free description repeats the other reader's structured identity.
                # Keep both snapshots, without a synthetic unilateral difference.
                continue
            if _empty(a) or _empty(b):
                sources[path] = "agent" if _empty(a) else "local"
                if field == "due_date" and not _empty(a) and _empty(b):
                    candidate["lines"][i][field] = canonical_read_value(field, a)
                # Optional OCR-only values must not fabricate Agent line facts.
                if not _empty(a) and _empty(b):
                    notes.append(f"{_field_label(path)}本机读 {_display(a)}，Agent 未读到。")
            elif not same_reading_field(field, a, b, left, right):
                conflicts[path] = {"local": deepcopy(a), "agent": deepcopy(b)}
                notes.append(f"{_field_label(path)}本机读 {_display(a)}，Agent 读 {_display(b)}。")
        if "due_date" in candidate["lines"][i]:
            candidate["lines"][i]["due_date"] = canonical_read_value(
                "due_date", candidate["lines"][i]["due_date"]
            )
        if i not in reverse and right.get("due_date") and _identity(right):
            observed = sorted(
                {
                    str(row["due_date"])
                    for row in local_lines
                    if _identity(row) == _identity(right) and row.get("due_date")
                }
            )
            if observed:
                path = f"lines.{i}.due_date"
                conflicts[path] = {
                    "local": "无法唯一定位原行；本机日期候选：" + "、".join(observed),
                    "agent": right["due_date"],
                }
    evidence = evidence_from(local, agent)
    counts = {
        int(value)
        for page in extraction.get("pages") or []
        for value in re.findall(
            r"明\s*细\s*行\s*数\s*[:：]\s*([1-9][0-9]{0,8})(?![0-9])", str(page.get("text", ""))
        )
    }
    if "printed_line_count" not in evidence and len(counts) == 1:
        evidence["printed_line_count"] = next(iter(counts))
    references, verified_rows = _complete_local_fields(
        candidate,
        local_lines,
        agent_lines,
        reverse,
        evidence,
        [local.get("warnings"), agent.get("warnings"), extraction.get("warnings")],
        notes,
    )
    resolved = resolve_numbers(candidate, conflicts, evidence)
    for path in sorted(resolved):
        _, index, field = path.split(".")
        notes.append(
            f"{_field_label(path)}按原单印出的数字核对，"
            f"采用 {_display(candidate['lines'][int(index)][field])}。"
        )
    questions = []
    for path, pair in conflicts.items():
        if (
            path.startswith("lines.")
            and path.rsplit(".", 1)[1]
            in ("quantity", "source_unit_price", "source_amount", "due_date")
            and path not in resolved
        ) or path == "due_date":
            instruction = (
                "请核对原单对应行，回复「交期改成 YYYY-MM-DD」。"
                if path.rsplit(".", 1)[-1] == "due_date"
                else "请核对这一格，也可回复「采用本机」或「采用 Agent」。"
            )
            questions.append(
                dict(
                    code="READING_CONFLICT",
                    field=path,
                    prompt=(
                        f"{_field_label(path)}：本机读 {_display(pair['local'])}，"
                        f"Agent 读 {_display(pair['agent'])}。" + instruction
                    ),
                )
            )
    questions.extend(printed_questions(candidate, evidence))
    return dict(
        local_reading=local,
        agent_reading=agent,
        candidate=candidate,
        sources=sources,
        conflicts=conflicts,
        questions=questions,
        notes=notes,
        printed_evidence=evidence,
        resolved_numeric=sorted(resolved),
        local_references=references,
        verified_printed_rows=verified_rows,
    )


def review_current_draft(comparison, order, previous, edits, selected_fields=()):
    """Carry only specific unchanged corrections; rebuild numeric questions by row."""
    # Keep the persisted correction key for old card fingerprints. New dated
    # drafts extend it only when a concrete date field has actually been edited.
    numeric = ("quantity", "source_unit_price", "source_amount", "due_date")

    def valid(field, value, line):
        return (
            valid_due_date(value)
            if field == "due_date"
            else _numeric(value, field, line) is not None
        )

    current = order.get("lines") or []
    baseline = (previous or {}).get("order", comparison["candidate"]).get("lines") or []
    old_to_new, _ = _align(baseline, current)
    corrections = {}
    prior_corrections = dict((previous or {}).get("draft_numeric_corrections", {}))
    for answer in (previous or {}).get("draft_choices", []) + (previous or {}).get(
        "accepted_answers", []
    ):
        path = answer["field"]
        if answer["code"] == "READING_CONFLICT" and path.startswith("lines."):
            _, index, field = path.split(".")
            if field in numeric and int(index) < len(baseline):
                prior_corrections[path] = baseline[int(index)].get(field)
    for path, value in prior_corrections.items():
        if path == "due_date":
            if same_reading_field("due_date", value, order.get("due_date"), order, order):
                corrections[path] = order.get("due_date")
            continue
        _, old_index, field = path.split(".")
        index = old_to_new.get(int(old_index))
        if index is not None and same_reading_field(
            field, value, current[index].get(field), current[index], current[index]
        ):
            corrections[f"lines.{index}.{field}"] = current[index].get(field)
    if "lines" in edits:
        for old_index, index in old_to_new.items():
            before, after = baseline[old_index], current[index]
            for field in numeric:
                if not same_reading_field(
                    field, before.get(field), after.get(field), before, after
                ):
                    if valid(field, after.get(field), after):
                        corrections[f"lines.{index}.{field}"] = after.get(field)
    for path in selected_fields:
        if path.startswith("lines."):
            _, index, field = path.split(".")
            if field in numeric and int(index) < len(current):
                row = current[int(index)]
                if valid(field, row.get(field), row):
                    corrections[path] = row[field]
        elif path == "due_date" and valid_due_date(order.get(path)):
            corrections[path] = order.get(path)
    if "due_date" in edits and valid_due_date(order.get("due_date")):
        corrections["due_date"] = order.get("due_date")
    original_to_current, unmatched_current = _align(
        comparison["candidate"].get("lines") or [], current
    )
    questions = []
    for question in comparison["questions"]:
        if question["code"] != "READING_CONFLICT" or not question["field"].startswith("lines."):
            if question["field"] not in corrections:
                questions.append(question)
            continue
        _, original_index, field = question["field"].split(".")
        index = original_to_current.get(int(original_index))
        if index is None:
            # Renaming two indistinguishable rows must not silently erase a
            # still disputed price. Only rows left after unique matches can own
            # this uncertainty; a deleted row has no remaining candidate.
            original = comparison["candidate"]["lines"][int(original_index)]
            possible = [
                i
                for i in unmatched_current
                if all(
                    same_reading_field(
                        key, original.get(key), current[i].get(key), original, current[i]
                    )
                    for key in (
                        "quantity",
                        "unit",
                        "source_unit_price",
                        "source_amount",
                        "due_date",
                    )
                    if key != field and not _empty(original.get(key))
                )
            ]
            pair = comparison["conflicts"][question["field"]]
            for i in possible:
                path = f"lines.{i}.{field}"
                if path not in corrections and not any(q["field"] == path for q in questions):
                    questions.append(
                        dict(
                            code="READING_CONFLICT",
                            field=path,
                            prompt=(
                                f"{_field_label(path)}：原第 {int(original_index) + 1} 行"
                                f"本机读 {_display(pair['local'])}，"
                                f"Agent 读 {_display(pair['agent'])}。"
                                + (
                                    "当前不能唯一定位原行。"
                                    "请核对对应行，回「交期改成 YYYY-MM-DD」。"
                                    if field == "due_date"
                                    else "改名后不能唯一定位原行，请核对这一格。"
                                )
                            ),
                        )
                    )
            continue
        path = f"lines.{index}.{field}"
        if path not in corrections:
            pair = comparison["conflicts"][question["field"]]
            questions.append(
                dict(
                    code="READING_CONFLICT",
                    field=path,
                    prompt=(
                        f"{_field_label(path)}：本机读 {_display(pair['local'])}，"
                        f"Agent 读 {_display(pair['agent'])}。"
                        + (
                            "请回「交期改成 YYYY-MM-DD」。"
                            if field == "due_date"
                            else "请核对这一格。"
                        )
                    ),
                )
            )
    comparison["questions"] = questions
    return corrections


def numeric_cross_checked(comparison: dict, *, pages: list[dict]) -> bool:
    """Only remove a blanket question when every ambiguous cell is accounted for."""
    local = comparison.get("local_reading", {}).get("lines") or []
    agent = comparison.get("agent_reading", {}).get("lines") or []
    if not local or len(local) != len(agent):
        return False
    matched, extra = _align(local, agent)
    if extra or len(matched) != len(local):
        return False
    return _located_numeric_ambiguities(comparison, pages, matched)


_AMBIGUOUS_NUMBER = re.compile(
    r"[0-9]+[ \t]*[．，·。][ \t]*[0-9]+|[0-9]+[ \t]+[.,][ \t]*[0-9]+"
    r"|[0-9]+[.,][ \t]+[0-9]+"
)
_ROW_NUMBER = re.compile(r"[0-9]+(?:[ \t]*[.,．，·。][ \t]*[0-9]+)?")


def page_coverage_complete(pages):
    """An explicit total requires every numbered page, even when both readers agree."""
    markers = [
        (int(current), int(total))
        for page in pages
        for current, total in re.findall(
            r"第\s*([0-9]+)\s*页\s*/?\s*共\s*([0-9]+)\s*页", str(page.get("text", ""))
        )
    ]
    if not markers:
        return True
    totals = {total for _, total in markers}
    return (
        len(totals) == 1
        and len(pages) == next(iter(totals))
        and {current for current, _ in markers} == set(range(1, len(pages) + 1))
    )


def table_coverage_resolved(comparison, pages):
    local = (comparison.get("local_reading") or {}).get("lines") or []
    agent = (comparison.get("agent_reading") or {}).get("lines") or []
    matched, extra = _align(local, agent)
    counts = [
        int(value)
        for page in pages
        for value in re.findall(
            r"明\s*细\s*行\s*数\s*[:：]\s*([0-9]+)(?![0-9])", str(page.get("text", ""))
        )
    ]
    return bool(
        counts
        and set(counts) == {len(local)}
        and len(local) == len(agent) == len(matched)
        and not extra
        and page_coverage_complete(pages)
    )


def _literal_span(value, row):
    literal = re.sub(r"\s+", "", str(value)) if not _empty(value) else ""
    return re.search(r"\s*".join(re.escape(c) for c in literal), row) if literal else None


def _located_numeric_ambiguities(comparison, pages, matched):
    """Resolve only raw numeric cells bound to a matched line and an explained value."""
    local = comparison["local_reading"]["lines"]
    agent = comparison["agent_reading"]["lines"]
    for page in pages:
        text = str(page.get("text", ""))
        rows = page.get("rows") or text.splitlines()

        # Text can be column-ordered while rows are spatially reconstructed.
        # Every ambiguous token must still occur in the row evidence exactly once.
        def token_key(value):
            return re.sub(r"\s+", "", value)

        if Counter(map(token_key, _AMBIGUOUS_NUMBER.findall(text))) != Counter(
            token_key(token) for row in rows for token in _AMBIGUOUS_NUMBER.findall(str(row))
        ):
            return False
        for raw in rows:
            row = str(raw)
            ambiguities = list(_AMBIGUOUS_NUMBER.finditer(row))
            if not ambiguities:
                continue
            located = []
            for i, line in enumerate(local):
                spans = [(key, _literal_span(line.get(key), row)) for key in _IDENTITY]
                spans = [(key, span) for key, span in spans if span is not None]
                if spans:
                    score = max(
                        3 if key == "item_code" else 2 if key == "description" else 1
                        for key, _ in spans
                    )
                    located.append((score, i, max(span.end() for _, span in spans)))
            if not located:
                return False
            best = max(score for score, _, _ in located)
            choices = [(i, end) for score, i, end in located if score == best]
            if len(choices) != 1:
                return False
            i, end = choices[0]
            tokens = list(_ROW_NUMBER.finditer(row, end))
            for ambiguity in ambiguities:
                positions = [
                    n for n, token in enumerate(tokens) if token.span() == ambiguity.span()
                ]
                if len(positions) != 1 or positions[0] > 2:
                    return False
                field = ("quantity", "source_unit_price", "source_amount")[positions[0]]
                left, right = local[i], agent[matched[i]]
                value = Decimal(re.sub(r"[．，·。,]", ".", token_key(ambiguity[0])))
                if not any(
                    _numeric(record.get(field), field, record) == value for record in (left, right)
                ):
                    return False
                path = f"lines.{i}.{field}"
                if not (
                    same_reading_field(field, left.get(field), right.get(field), left, right)
                    or path in comparison.get("sources", {})
                    or path in comparison.get("conflicts", {})
                ):
                    return False
    return True
