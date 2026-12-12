"""FF-authored review and one-use confirmation, without model-authored authority."""

import copy
import hashlib
import json
import re
from datetime import date, datetime, timedelta
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.orders.application.chat_card import build_chat_card, card_closing
from factoryflow.modules.orders.application.chat_reading_answers import (
    apply_reading_answers,
    unchanged_choices,
)
from factoryflow.modules.orders.application.dual_read import (
    canonical_item_code,
    canonical_read_value,
    compare_readings,
    review_current_draft,
)
from factoryflow.modules.orders.application.service import OrderService, evidence_content
from factoryflow.modules.orders.domain.order import prepare_order, required_text

_ORDER_FIELDS = {"order_number", "business_date", "currency", "lines", "due_date"}
_LINE_FIELDS = {
    "due_date",
    "description",
    "quantity",
    "unit",
    "source_unit_price",
    "source_amount",
    "item_code",
    "item_name",
    "specification",
}
# These questions require corrected legal facts; a reassuring reply never replaces them.
_FACT_QUESTIONS = {
    "NEW_CUSTOMER",
    "REQUIRED_FIELD",
    "UNIT_UNKNOWN",
    "DUE_DATE_UNCERTAIN",
    "ORDER_INPUT_INVALID",
    "PRINTED_ROW_STRUCTURE",
    "PRINTED_TOTAL_MISMATCH",
    "PRINTED_ROW_AMOUNT_MISMATCH",
    "PRINTED_EVIDENCE_CONFLICT",
}
_NEXT_HEADER = re.compile(
    r"(?:客户订单号|客户单号|订单编号|订单号|订单日期|下单日期|交货日期|交货期|交期|币种|"
    r"Order\s+(?:No\.?|Number|Date)|Delivery\s+Date|Due\s+Date|Currency)\s*[:：]",
    re.I,
)


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _channel(client, conversation_id):
    return (
        required_text(client, "client", 100),
        required_text(conversation_id, "conversation_id", 200),
    )


def _describe_item(line):
    fields = ("item_code", "item_name", "specification")
    if any(line.get(field) is not None for field in fields):
        line["description"] = " ".join(
            str(line[field]).strip() for field in fields if line.get(field)
        )


def _edited_lines(base_order, edits):
    lines = copy.deepcopy(base_order.get("lines") or [])
    seen = set()
    for edit in edits:
        number = edit.get("line_number")
        values = {key: value for key, value in edit.items() if key != "line_number"}
        if (
            type(number) is not int
            or not 1 <= number <= len(lines)
            or number in seen
            or not values
            or values.keys() - _LINE_FIELDS
        ):
            raise BusinessError("INVALID_INPUT", field="row_edits")
        seen.add(number)
        line = lines[number - 1]
        line.update(values)
        if "description" in values:
            _describe_item(line)
            if line["description"] != values["description"]:
                raise BusinessError("INVALID_INPUT", field="row_edits.description")
    return lines


class ChatOrders:
    def __init__(self, transaction, extraction_detail, *, require_single_source=False):
        self.transaction = transaction
        self.require_single_source = require_single_source
        self.extraction_detail = (
            extraction_detail.detail if hasattr(extraction_detail, "detail") else extraction_detail
        )

    @staticmethod
    def _questions(card, accepted):
        answered = {(a["code"], a["field"]) for a in accepted}
        return [
            q
            for q in card["questions"]
            if q["code"] in _FACT_QUESTIONS or (q["code"], q["field"]) not in answered
        ]

    @staticmethod
    def _answers(values):
        if values is None:
            return []
        if not isinstance(values, list) or len(values) > 500:
            raise BusinessError("INVALID_INPUT", field="answers")
        result = []
        for value in values:
            if not isinstance(value, dict) or set(value) != {"code", "field", "answer"}:
                raise BusinessError("INVALID_INPUT", field="answers")
            result.append({k: required_text(value[k], f"answers.{k}", 2000) for k in value})
        if len({(a["code"], a["field"]) for a in result}) != len(result):
            raise BusinessError("INVALID_INPUT", field="answers")
        return result

    @staticmethod
    def _order(extraction, customer_id, changes, *, comparison_draft=False):
        if not isinstance(changes, dict) or set(changes) - _ORDER_FIELDS:
            raise BusinessError("INVALID_INPUT", field="changes")
        for key, value in changes.items():
            if key != "lines" and value is not None and not isinstance(value, str):
                raise BusinessError("INVALID_INPUT", field=f"changes.{key}")
        candidate = extraction.get("candidate") or {}
        order = {k: copy.deepcopy(candidate.get(k)) for k in _ORDER_FIELDS}
        # Extraction review metadata is evidence, never a business line field.
        # Strip it only from source observations; changes keep their strict whitelist.
        if isinstance(order.get("lines"), list):
            for line in order["lines"]:
                if isinstance(line, dict):
                    line.pop("review_reasons", None)
        order.update(copy.deepcopy(changes))
        order["customer_id"] = str(customer_id) if customer_id else None
        lines = order.get("lines") or []
        # Unmatched rows from the two readings must be visible. The domain still
        # rejects an order over 200 rows until the human reconciles the draft.
        if not isinstance(lines, list) or (not comparison_draft and len(lines) > 200):
            raise BusinessError("INVALID_INPUT", field="lines")
        for line in lines:
            if not isinstance(line, dict) or set(line) - _LINE_FIELDS:
                raise BusinessError("INVALID_INPUT", field="lines")
            if any(value is not None and not isinstance(value, str) for value in line.values()):
                raise BusinessError("INVALID_INPUT", field="lines")
            if comparison_draft:
                for field in ("source_amount", "source_unit_price"):
                    value = line.get(field)
                    if isinstance(value, str) and not value.strip():
                        line[field] = None
            if "due_date" in line:
                line["due_date"] = canonical_read_value("due_date", line["due_date"])
            _describe_item(line)
        order["lines"] = lines
        return order

    @staticmethod
    def _context(
        work,
        actor,
        extraction,
        order,
        comparison=None,
        reading_name=None,
        *,
        item_code_overrides=None,
    ):
        names = set()
        candidate_name = (extraction.get("candidate") or {}).get("customer_name")
        if isinstance(candidate_name, str) and candidate_name.strip():
            name = _NEXT_HEADER.split(candidate_name, maxsplit=1)[0].strip()
            if name:
                names.add(name)
        for page in extraction.get("pages") or []:
            raw = (
                str(page.get("text", ""))
                + "\n"
                + "\n".join(str(row) for row in page.get("rows") or [])
            )
            names.update(
                name
                for match in re.findall(
                    r"(?:^|[\n\r|；;])\s*(?:客户名称|Customer\s+Name)\s*[:：]\s*([^\n\r|；;]+)",
                    raw,
                    re.IGNORECASE,
                )
                if (name := _NEXT_HEADER.split(match, maxsplit=1)[0].strip())
            )
        customer = None
        if order.get("customer_id"):
            customer = work.customers.lock(actor, UUID(order["customer_id"]))
        elif reading_name or len(names) == 1:
            # Only an explicitly labeled unique original name may match an existing
            # identity. No fuzzy selection or automatic customer creation.
            matches = work.chat.matching_customers(actor, reading_name or next(iter(names)))
            if len(matches) == 1:
                customer = work.customers.lock(actor, matches[0])
                order["customer_id"] = customer["id"]
        units, duplicates, historical_codes = work.chat.context(
            actor,
            order.get("customer_id"),
            order.get("order_number"),
            order.get("lines"),
            compare_item_codes=comparison is not None,
        )
        if comparison is not None:
            comparison["historical_item_codes"] = historical_codes
            if item_code_overrides is not None:
                source_lines = comparison["candidate"]["lines"]
                for index, line in enumerate(order.get("lines") or []):
                    code = line.get("item_code")
                    if not code or index in item_code_overrides:
                        continue
                    key = canonical_item_code(code)
                    # A retired historical order must not leave its spelling on a new card.
                    raw = (
                        source_lines[index].get("item_code") if index < len(source_lines) else None
                    )
                    fallback = raw if canonical_item_code(raw) == key else code
                    preferred = historical_codes.get(key, fallback)
                    if preferred != code:
                        line["item_code"] = preferred
                        _describe_item(line)
            units = {
                line.get("item_code") or line.get("description"): units.get(
                    canonical_item_code(line["item_code"])
                    if line.get("item_code")
                    else line.get("description"),
                    set(),
                )
                for line in order.get("lines") or []
            }
        # Source observations stay immutable. Only a differing current draft field
        # can replace that field's source-format question during review.
        corrected_fields = set()
        source_lines = (extraction.get("candidate") or {}).get("lines") or []
        for index, line in enumerate(order.get("lines") or []):
            source = source_lines[index] if index < len(source_lines) else {}
            for field in ("quantity", "source_unit_price", "due_date"):
                if line.get(field) != source.get(field) or (
                    field == "quantity" and line.get("unit") != source.get("unit")
                ):
                    corrected_fields.add(f"lines.{index}.{field}")
        card = build_chat_card(
            extraction=extraction,
            order=order,
            customer_name=customer["full_name"] if customer else reading_name,
            known_customer=customer is not None,
            historical_units=units,
            duplicate_order_numbers=duplicates,
            due_date=order.get("due_date"),
            comparison=comparison,
            corrected_fields=corrected_fields,
        )
        if customer and (
            (names and names != {customer["full_name"]})
            or (reading_name and reading_name != customer["full_name"])
        ):
            question = {
                "code": "CUSTOMER_IDENTITY_MISMATCH",
                "field": "customer_id",
                "prompt": "所选客户与原件明确客户名称不一致，请核对客户身份和映射。",
            }
            card["questions"].append(question)
        try:
            prepare_order(order)
        except (BusinessError, QuantityError) as error:
            field = getattr(error, "field", None)
            if isinstance(error, QuantityError):
                for index, line in enumerate(order.get("lines") or []):
                    try:
                        confirm_quantity(line.get("quantity"), line.get("unit"))
                    except QuantityError:
                        field = f"lines.{index}.quantity"
                        break
            if not order.get("customer_id"):
                field = "customer_id"
            elif order.get("currency") not in ("CNY", "USD"):
                field = "currency"
            else:
                try:
                    date.fromisoformat(order.get("business_date"))
                except TypeError, ValueError:
                    field = "business_date"
            titles = {
                "customer_id": "客户",
                "business_date": "订单日期（年-月-日）",
                "currency": "币种",
                "quantity": "数量",
                "source_unit_price": "单价",
                "source_amount": "金额",
                "unit": "单位",
                "order_number": "客户单号",
                "due_date": "交期（年-月-日）",
            }
            title = titles.get((field or "").rsplit(".", 1)[-1], "明细")
            if field and field.startswith("lines."):
                title = f"第 {int(field.split('.')[1]) + 1} 行{title}"
            question = {
                "code": "ORDER_INPUT_INVALID",
                "field": field or "lines",
                "prompt": f"请补充或更正{title}。",
            }
            if not any(q["field"] == question["field"] for q in card["questions"]):
                card["questions"].append(question)
        context = _digest(
            {
                "order": order,
                "customer": customer,
                "units": {k: sorted(v) for k, v in units.items()},
                "duplicates": sorted(duplicates),
                "trace": extraction["trace_hash"],
                **(
                    {
                        "dual_read": _digest(comparison["agent_reading"]),
                        "single_source_policy": comparison["require_single_source"],
                        "reading_name": reading_name,
                        "historical_item_codes": historical_codes,
                    }
                    if comparison is not None
                    else {}
                ),
            }
        )
        return card, context

    def _comparison(self, first, extraction, reading):
        sealed = first.get("dual_read") if first else None
        if first and reading is not None and not sealed:
            raise BusinessError("CHAT_READING_ALREADY_EXPOSED", 409)
        if sealed:
            if (reading is not None and reading != sealed["agent_reading"]) or (
                str(extraction["extraction_id"]) != first["extraction_id"]
            ):
                raise BusinessError("CHAT_READING_LOCKED", 409)
            reading = sealed["agent_reading"]
        if reading is None:
            return None
        comparison = compare_readings(
            extraction, reading, require_single_source=self.require_single_source
        )
        comparison["require_single_source"] = self.require_single_source
        return comparison

    def prepare(
        self,
        actor,
        *,
        extraction_id,
        customer_id=None,
        changes=None,
        row_edits=None,
        answers=None,
        previous_id=None,
        client="mobile",
        conversation_id="default",
        verified_answers=None,
        original_first=False,
        agent_reading=None,
    ):
        actor.require_write()
        client, conversation_id = _channel(client, conversation_id)
        extraction = self.extraction_detail(actor, UUID(str(extraction_id)))
        if extraction.get("purpose") != "sales_order":
            raise BusinessError("SOURCE_PURPOSE_MISMATCH", 409)
        changes = {} if changes is None else changes
        if not isinstance(changes, dict) or set(changes) - _ORDER_FIELDS:
            raise BusinessError("INVALID_INPUT", field="changes")
        proposed_answers = self._answers(answers)
        new_choices = [a for a in proposed_answers if a["code"] == "READING_CONFLICT"]
        with self.transaction() as work:
            work.chat.lock(actor, extraction["source_id"])
            previous = None
            latest = work.chat.latest(actor, extraction["source_id"], client, conversation_id)
            first = work.chat.first_preview(actor, extraction["source_id"])
            comparison = self._comparison(first, extraction, agent_reading)
            if original_first and latest is None and proposed_answers:
                raise BusinessError("CHAT_PREPARE_ORIGINAL_FIRST", 409)
            if previous_id is not None:
                previous = work.chat.get(actor, UUID(str(previous_id)), client, conversation_id)
                if previous["source_id"] != extraction["source_id"] or previous != latest:
                    raise BusinessError("CHAT_SUPERSEDED", 409)
                if work.chat.confirmation(actor, UUID(previous["prepared_id"])):
                    raise BusinessError("CHAT_ALREADY_CONFIRMED", 409)
            elif latest is not None:
                # Omitting previous_id is a transport retry, never an escape from
                # this source/conversation's outstanding human review questions.
                previous = latest
            if previous and not row_edits and isinstance(changes.get("lines"), list):
                # Omitting a previously explicit date in a full row replacement clears it.
                changes = copy.deepcopy(changes)
                for old, line in zip(
                    previous["order"].get("lines", []), changes["lines"], strict=False
                ):
                    if isinstance(line, dict) and "due_date" in old:
                        line.setdefault("due_date", None)
            if row_edits:
                if "lines" in changes:
                    raise BusinessError("INVALID_INPUT", field="row_edits")
                if previous is not None:
                    base_order = previous["order"]
                elif comparison is not None:
                    base_order = comparison["candidate"]
                else:
                    base_order = self._order(extraction, None, {})
                changes = {**changes, "lines": _edited_lines(base_order, row_edits)}
            edits = changes
            if work.chat.imported(actor, extraction["source_id"]):
                raise BusinessError("SOURCE_ALREADY_IMPORTED", 409)
            # A spoken field choice edits this specific draft. It never authorizes an order.
            if new_choices and (previous_id is None or comparison is None):
                raise BusinessError("INVALID_INPUT", field="previous_id")
            if new_choices and work.chat.now() >= datetime.fromisoformat(previous["expires_at"]):
                raise BusinessError("CHAT_PREPARED_EXPIRED", 409)
            # Trusted callbacks acquire the grant/organization lock. Keep lock
            # ordering source -> grant -> customer, matching confirm/host-reply.
            verified = []
            if previous is not None and verified_answers is not None:
                if not callable(verified_answers):
                    raise BusinessError("CHAT_HUMAN_ANSWER_REQUIRED", 403)
                verified = self._answers(verified_answers(work, actor, previous))
            if verified or new_choices:
                available = {(q["code"], q["field"]) for q in previous["unresolved_questions"]}
                if any((a["code"], a["field"]) not in available for a in verified + new_choices):
                    raise BusinessError("INVALID_INPUT", field="answers")
            reading_name = None
            carried_choices = []
            draft_choices = list(new_choices)
            if comparison is None:
                if previous:
                    base = {
                        k: copy.deepcopy(v)
                        for k, v in previous["order"].items()
                        if k in _ORDER_FIELDS
                    }
                    base.update(changes)
                    changes = base
                    customer_id = customer_id or previous["order"].get("customer_id")
                order = self._order(extraction, customer_id, changes)
            else:
                merged = copy.deepcopy(comparison["candidate"])
                if previous:
                    # A retry with no previous_id must not reset corrected facts.
                    merged.update(
                        {
                            k: copy.deepcopy(v)
                            for k, v in previous["order"].items()
                            if k in _ORDER_FIELDS
                        }
                    )
                    customer_id = customer_id or previous["order"].get("customer_id")
                    carried_choices = unchanged_choices(
                        previous, comparison, edits, previous["accepted_answers"]
                    )
                    draft_choices = (
                        unchanged_choices(
                            previous, comparison, edits, previous.get("draft_choices", [])
                        )
                        + new_choices
                    )
                merged.update(copy.deepcopy(changes))
                selections = carried_choices + verified + draft_choices
                apply_reading_answers(comparison, merged, edits, selections)
                if any(
                    a["field"] == "customer_name" and a["code"] == "READING_CONFLICT"
                    for a in selections
                ):
                    customer_id = None
                reading_name = merged.get("customer_name")
                order = self._order({"candidate": merged}, customer_id, {}, comparison_draft=True)
            overrides = set((previous or {}).get("item_code_overrides", []))
            if comparison is not None and previous and "item_code_overrides" not in previous:
                # Old cards cannot prove which spellings were human corrections.
                overrides.update(range(len(previous["order"].get("lines") or [])))
            if comparison is not None and "lines" in edits:
                old_lines = (previous or {}).get("order", comparison["candidate"]).get(
                    "lines"
                ) or []
                overrides.update(
                    index
                    for index, line in enumerate(edits["lines"] or [])
                    if index >= len(old_lines)
                    or line.get("item_code") != old_lines[index].get("item_code")
                )
            overrides.update(
                int(answer["field"].split(".")[1])
                for answer in verified + new_choices
                if answer["code"] == "READING_CONFLICT" and answer["field"].endswith(".item_code")
            )
            numeric_corrections = (
                review_current_draft(
                    comparison,
                    order,
                    previous,
                    edits,
                    [a["field"] for a in selections if a["code"] == "READING_CONFLICT"]
                    + [
                        f"lines.{edit['line_number'] - 1}.due_date"
                        for edit in row_edits or []
                        if "due_date" in edit
                    ],
                )
                if comparison is not None
                else {}
            )
            card, context = self._context(
                work,
                actor,
                extraction,
                order,
                comparison,
                reading_name,
                item_code_overrides=overrides,
            )
            accepted = []
            if previous is not None and previous["context_sha256"] == context:
                # Already verified answers remain evidence only for identical facts.
                accepted = [
                    a
                    for a in previous["accepted_answers"]
                    if comparison is None or a["code"] != "READING_CONFLICT"
                ]
            if verified or carried_choices:
                by_question = {(a["code"], a["field"]): a for a in accepted}
                by_question.update({(a["code"], a["field"]): a for a in carried_choices + verified})
                accepted = list(by_question.values())
            if comparison is None and previous is not None:
                # Recomputed field checks replace stale questions after legal corrections;
                # source/page uncertainty still requires its own human evidence.
                answered = {(a["code"], a["field"]) for a in verified + new_choices}
                present = {(q["code"], q["field"]) for q in card["questions"]}
                for question in previous["unresolved_questions"]:
                    identity = (question["code"], question["field"])
                    if (
                        question["code"] == "READING_SINGLE_SOURCE"
                        and not self.require_single_source
                    ):
                        continue
                    if question["code"] in {
                        "NEW_CUSTOMER",
                        "CUSTOMER_IDENTITY_MISMATCH",
                        "SOURCE_LINE_COUNT",
                        "REQUIRED_FIELD",
                        "ORDER_INPUT_INVALID",
                        "UNIT_UNKNOWN",
                        "QUANTITY_UNCERTAIN",
                        "PRICE_UNCERTAIN",
                        "UNIT_HISTORY_CONFLICT",
                        "POSSIBLE_DUPLICATE",
                        "DUE_DATE_UNCERTAIN",
                    }:
                        continue
                    if identity not in answered and identity not in present:
                        card["questions"].append(copy.deepcopy(question))
                        present.add(identity)
            unresolved = self._questions(card, accepted + draft_choices)
            if comparison is not None:
                # The displayed question numbers are the numbers the trusted host binds.
                card["questions"] = unresolved
            # Every question, including inherited/custom questions, gets the same
            # visible number used by the trusted reply adapter's field mapping.
            text = card["text"].split("\n需要你确认的问题：", 1)[0]
            if previous is not None or changes or customer_id:
                differences = []
                old = (previous or {}).get("order")
                if old is None:
                    old = self._order(
                        {"candidate": comparison["candidate"]} if comparison else extraction,
                        None,
                        {},
                        comparison_draft=comparison is not None,
                    )
                labels = {
                    "due_date": "交期",
                    "item_code": "料号",
                    "item_name": "名称",
                    "specification": "规格",
                    "description": "描述",
                    "quantity": "数量",
                    "unit": "单位",
                    "source_unit_price": "单价",
                    "source_amount": "金额",
                }
                for field in (
                    "customer_id",
                    "order_number",
                    "business_date",
                    "currency",
                    "due_date",
                ):
                    if old.get(field) != order.get(field):
                        if field == "customer_id":
                            before = "已选择" if old.get(field) else "未选择"
                            differences.append(f"客户：{before} → 已选择（见下方客户）。")
                        else:
                            title = {
                                "order_number": "客户单号",
                                "business_date": "订单日期",
                                "currency": "币种",
                                "due_date": "交期",
                            }[field]
                            differences.append(
                                f"{title}：{json.dumps(old.get(field), ensure_ascii=False)} → "
                                f"{json.dumps(order.get(field), ensure_ascii=False)}"
                            )
                before_lines, after_lines = old.get("lines") or [], order.get("lines") or []
                for i in range(max(len(before_lines), len(after_lines))):
                    before = before_lines[i] if i < len(before_lines) else {}
                    after = after_lines[i] if i < len(after_lines) else {}
                    for field in sorted(set(before) | set(after)):
                        if before.get(field) != after.get(field):
                            differences.append(
                                f"第 {i + 1} 行{labels.get(field, field)}："
                                f"{json.dumps(before.get(field), ensure_ascii=False)} → "
                                f"{json.dumps(after.get(field), ensure_ascii=False)}"
                            )
                if differences:
                    # JSON-quoted values cannot manufacture lines in the authored card.
                    text = "这次改了什么：\n" + "\n".join(differences) + "\n" + text
            text += "\n需要你确认的问题：\n" + (
                "\n".join(
                    f"{index}. {question['prompt']}"
                    for index, question in enumerate(card["questions"], 1)
                )
                or "无"
            )
            text += "\n" + card_closing(bool(unresolved))
            if accepted:
                text += "\n已核验的人工回答：\n" + "\n".join(
                    json.dumps(a, ensure_ascii=False, sort_keys=True) for a in accepted
                )
            sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
            now = work.chat.now()
            # A read/recovery prepare after a field choice must reuse that
            # card's original request fingerprint, rather than silently issuing
            # a new card just because the retry omitted the old answers array.
            fingerprint_answers = proposed_answers
            if previous and not proposed_answers and not edits and previous["order"] == order:
                fingerprint_answers = previous["answers"]
            fingerprint = _digest(
                {
                    "order": order,
                    "answers": fingerprint_answers,
                    "context": context,
                    "accepted": accepted,
                    **(
                        {"draft_numeric_corrections": numeric_corrections}
                        if numeric_corrections
                        else {}
                    ),
                    **({"draft_choices": draft_choices} if draft_choices else {}),
                }
            )
            if (
                previous_id is None
                and latest
                and latest["fingerprint"] == fingerprint
                and datetime.fromisoformat(latest["expires_at"]) > now
                and not work.chat.confirmation(actor, UUID(latest["prepared_id"]))
            ):
                return latest
            valid = True
            try:
                prepare_order(order)
            except BusinessError, QuantityError:
                valid = False
            identifier = uuid7()
            result = {
                "prepared_id": str(identifier),
                "source_id": extraction["source_id"],
                "extraction_id": str(extraction_id),
                "actor_id": str(actor.user_id),
                "client": client,
                "conversation_id": conversation_id,
                "order": order,
                "text": text,
                "sha256": sha256,
                "questions": card["questions"],
                "unresolved_questions": unresolved,
                "answers": fingerprint_answers,
                "accepted_answers": accepted,
                "ready": not unresolved and valid,
                "created_at": now.isoformat(),
                "expires_at": (now + timedelta(minutes=30)).isoformat(),
                "context_sha256": context,
                "fingerprint": fingerprint,
            }
            if numeric_corrections:
                result["draft_numeric_corrections"] = numeric_corrections
            if comparison is not None:
                if draft_choices:
                    result["draft_choices"] = draft_choices
                result["dual_read"] = {
                    "local_reading": comparison["local_reading"],
                    "agent_reading": comparison["agent_reading"],
                    "historical_item_codes": comparison["historical_item_codes"],
                    "client": first["client"] if first else client,
                    "conversation_id": first["conversation_id"] if first else conversation_id,
                }
                result["reading_name"] = reading_name
                result["item_code_overrides"] = sorted(overrides)
                result["single_source_policy"] = self.require_single_source
            work.chat.save(actor, "chat.prepare", identifier, {"fingerprint": fingerprint}, result)
            return result

    def confirm(
        self,
        actor,
        prepared_id,
        card_sha256,
        approval,
        *,
        validate_approval,
        client="mobile",
        conversation_id="default",
    ):
        actor.require_write()
        client, conversation_id = _channel(client, conversation_id)
        prepared_id = UUID(str(prepared_id))
        with self.transaction() as work:
            prepared = work.chat.get(actor, prepared_id, client, conversation_id)
            work.chat.lock(actor, prepared["source_id"])
            if not callable(validate_approval):
                raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
            trusted = validate_approval(work, actor, approval, prepared)
            if not isinstance(trusted, dict):
                raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
            relayed = trusted.get("confirmation_evidence") == "client_relay"
            if not (relayed or trusted.get("event_id")):
                raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
            if card_sha256 != prepared["sha256"]:
                raise BusinessError("CHAT_CARD_MISMATCH", 409)
            existing = work.chat.confirmation(actor, prepared_id)
            if existing is not None:
                if relayed:
                    return existing
                raise BusinessError("CHAT_ALREADY_CONFIRMED", 409)
            if work.chat.now() >= datetime.fromisoformat(prepared["expires_at"]):
                raise BusinessError("CHAT_PREPARED_EXPIRED", 409)
            latest = work.chat.latest(actor, prepared["source_id"], client, conversation_id)
            if latest["prepared_id"] != str(prepared_id):
                raise BusinessError("CHAT_SUPERSEDED", 409)
            if not prepared["ready"] or prepared["unresolved_questions"]:
                raise BusinessError("CHAT_QUESTIONS_UNRESOLVED", 409)
            extraction = self.extraction_detail(actor, UUID(prepared["extraction_id"]))
            comparison = (
                self._comparison(prepared, extraction, None) if prepared.get("dual_read") else None
            )
            _, context = self._context(
                work,
                actor,
                extraction,
                copy.deepcopy(prepared["order"]),
                comparison,
                prepared.get("reading_name"),
            )
            if context != prepared["context_sha256"]:
                raise BusinessError("CHAT_CONTEXT_CHANGED", 409)
            if work.chat.now() >= datetime.fromisoformat(prepared["expires_at"]):
                raise BusinessError("CHAT_PREPARED_EXPIRED", 409)
            evidence = {
                "method": "mobile_chat",
                "prepared_id": str(prepared_id),
                "client": client,
                "conversation_id": conversation_id,
                "source_id": prepared["source_id"],
                "extraction_id": prepared["extraction_id"],
                "card_text": prepared["text"],
                "card_sha256": prepared["sha256"],
                "answers": prepared["accepted_answers"],
                "approval": trusted,
                "actor_id": str(actor.user_id),
                "confirmed_at": work.chat.now().isoformat(),
                "due_date": prepared["order"].get("due_date"),
            }
            if "dual_read" in prepared:
                evidence["dual_read"] = prepared["dual_read"]
            if prepared.get("draft_choices"):
                evidence["draft_choices"] = prepared["draft_choices"]
            payload = {**prepared["order"], "extraction_id": prepared["extraction_id"]}
            # This command owns the normal order journal. The chat repository has a
            # separate Journal instance, so neither command can overwrite its digest.
            if payload.get("due_date"):
                # A header date is the default for absent row dates. An explicit null
                # clears just that row. Leave the card and both original readings intact.
                due = canonical_read_value("due_date", payload["due_date"])
                payload["lines"] = [{"due_date": due, **line} for line in payload["lines"]]
            domain_order = prepare_order(payload)
            command_payload = {
                "customer_id": str(domain_order.customer_id),
                **evidence_content(domain_order),
                "extraction_id": prepared["extraction_id"],
            }
            prior = work.journal.claim(actor, "order.confirm", prepared_id, command_payload)
            if prior is not None:
                raise BusinessError("CHAT_ALREADY_CONFIRMED", 409)
            result = OrderService._confirm_in_work(
                work,
                actor,
                payload,
                mobile_confirmation=evidence,
            )
            work.journal.finish(actor, "order.confirm", prepared_id, result)
            receipt = {
                **result,
                "prepared_id": str(prepared_id),
                "actor_id": str(actor.user_id),
                "client": client,
                "conversation_id": conversation_id,
                "source_id": prepared["source_id"],
                "extraction_id": prepared["extraction_id"],
                "card_sha256": prepared["sha256"],
                "confirmed_at": evidence["confirmed_at"],
                "confirmation_method": "mobile_chat",
                "confirmation_evidence": "client_relay" if relayed else "host_reply",
                "order_number": domain_order.order_number,
                "customer_name": work.customers.require(actor, domain_order.customer_id)[
                    "full_name"
                ],
            }
            work.chat.save(
                actor, "chat.confirm", prepared_id, {"card_sha256": card_sha256}, receipt
            )
            return receipt

    def read(self, actor, prepared_id, *, client="mobile", conversation_id="default"):
        client, conversation_id = _channel(client, conversation_id)
        with self.transaction() as work:
            return work.chat.get(actor, UUID(str(prepared_id)), client, conversation_id)

    def confirmation(self, actor, prepared_id, *, client="mobile", conversation_id="default"):
        client, conversation_id = _channel(client, conversation_id)
        with self.transaction() as work:
            identifier = UUID(str(prepared_id))
            work.chat.get(actor, identifier, client, conversation_id)
            result = work.chat.confirmation(actor, identifier)
            return {
                "prepared_id": str(identifier),
                "outcome": "confirmed" if result else "unknown",
                "command_result": result,
            }

    def recent(self, actor, limit=20):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BusinessError("INVALID_INPUT", field="limit")
        with self.transaction() as work:
            return {"items": work.chat.recent(actor, limit)}
