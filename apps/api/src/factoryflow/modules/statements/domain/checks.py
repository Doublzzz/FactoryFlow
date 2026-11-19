"""Bounded statement facts and proposed findings; no model or persistence I/O."""

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.statements.domain.draft import canonical, source_key

CONTEXT_SCHEMA = "statement-check-context-v1"
MAX_LINES = 100
MAX_CONTEXT_BYTES = 128 * 1024
SOURCE_FIELDS = (
    "delivery_id",
    "order_line_id",
    "order_id",
    "revision_id",
    "customer_id",
    "delivery_date",
    "order_number",
    "line_number",
    "description",
    "item_code",
    "item_name",
    "specification",
    "quantity",
    "source_unit",
    "canonical_unit",
    "quantity_policy",
    "source_unit_price",
    "source_amount",
    "currency",
)
APPROVAL_FIELDS = (
    "id",
    "statement_id",
    "quantity",
    "version",
    "unit_price",
    "target_start",
    "target_end",
    "reserved_quantity",
    "settled_quantity",
    "available_quantity",
    "sent_id",
    "feedback_id",
)
REVIEW_FIELDS = ("id", "statement_id", "quantity", "version", "remaining_quantity")
ALLOCATION_FIELDS = (
    "id",
    "statement_id",
    "approval_id",
    "quantity",
    "unit_price",
    "status",
    "version",
)
TRANSFER_FIELDS = (
    "id",
    "statement_id",
    "review_id",
    "approval_id",
    "quantity",
    "status",
    "version",
)


def pick(row, fields):
    return {field: row.get(field) for field in fields}


def feedback_choice(row):
    note = row["note"]
    if len(note) > 500:
        raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
    return pick(row, ("id", "statement_id", "statement_version", "occurred_on", "note")) | {
        "has_attachment": bool(row.get("object_hash")),
        "has_text": bool(note.strip()),
    }


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def context_snapshot(statement, feedback, related):
    if (
        feedback["kind"] != "feedback"
        or feedback["statement_id"] != statement["id"]
        or feedback["customer_id"] != statement["customer_id"]
    ):
        raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
    if (
        len(statement["lines"]) > MAX_LINES
        or len(statement.get("settlement_lines", [])) > MAX_LINES
    ):
        raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
    selected = feedback_choice(feedback)
    current = feedback["statement_version"] == statement["version"]
    ordinary = {source_key(row): row for row in statement["lines"]}
    rows = dict(ordinary)
    for row in statement.get("settlement_lines", []):
        rows.setdefault(source_key(row), row | {"quantity": "0", "status": "released"})
    if len(rows) > MAX_LINES:
        raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
    lines = []
    for key, row in sorted(rows.items()):
        approvals = sorted(
            (r for r in related["approvals"] if source_key(r) == key), key=lambda r: r["id"]
        )
        reviews = sorted(
            (r for r in related["reviews"] if source_key(r) == key), key=lambda r: r["id"]
        )
        approval_ids, review_ids = {r["id"] for r in approvals}, {r["id"] for r in reviews}
        allocations = sorted(
            (r for r in related["allocations"] if r["approval_id"] in approval_ids),
            key=lambda r: r["id"],
        )
        transfers = sorted(
            (r for r in related["transfers"] if r["review_id"] in review_ids),
            key=lambda r: r["id"],
        )
        lines.append(
            {
                "source_ref": "/".join(key),
                "source": pick(row["source"], SOURCE_FIELDS),
                "draft_quantity": row["quantity"],
                "unit_price": row["unit_price"],
                "status": row["status"],
                "external_document_number": row.get("external_document_number", ""),
                "approvals": [pick(r, APPROVAL_FIELDS) for r in approvals],
                "reviews": [pick(r, REVIEW_FIELDS) for r in reviews],
                "allocations": [pick(r, ALLOCATION_FIELDS) for r in allocations],
                "transfers": [pick(r, TRANSFER_FIELDS) for r in transfers],
                "can_review": bool(
                    statement["status"] == "draft"
                    and current
                    and selected["has_text"]
                    and row["status"] == "included"
                    and Decimal(row["quantity"]) > 0
                    and Decimal(row["quantity"]) == Decimal(row["source"]["quantity"])
                    and not approvals
                    and not reviews
                ),
            }
        )
    limitations = ["TEXT_ONLY", "PAYMENT_NOT_RECORDED", "FEEDBACK_SEND_LINK_UNCONFIRMED"]
    if selected["has_attachment"]:
        limitations.append("ATTACHMENT_NOT_READ")
    if not selected["has_text"]:
        limitations.append("NO_TEXT")
    if not current:
        limitations.append("FEEDBACK_VERSION_MISMATCH")
    result = {
        "kind": "context",
        "schema_version": CONTEXT_SCHEMA,
        "statement": pick(
            statement,
            (
                "id",
                "customer_id",
                "customer_name",
                "period_start",
                "period_end",
                "currency",
                "status",
                "version",
            ),
        ),
        "feedback": selected,
        "feedback_current": current,
        "lines": lines,
        # Context groups sources across periods; the original positional amount array
        # cannot be mapped onto this list. Retain only the server-calculated totals.
        "calculation": pick(
            statement["calculation"],
            ("priced_subtotal", "tax_base", "tax_amount", "total", "warnings"),
        ),
        "limitations": limitations,
    }
    content = canonical_bytes(result)
    if len(content) > MAX_CONTEXT_BYTES:
        raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
    return result | {"context_digest": hashlib.sha256(content).hexdigest()}


FINDING_FIELDS = {
    "source_ref",
    "kind",
    "quote",
    "reported_quantity",
    "reported_unit",
    "quantity_scope",
    "reason",
    "question",
}
FINDING_KINDS = {
    "quantity_difference",
    "next_period",
    "unit_mismatch",
    "needs_confirmation",
    "no_issue",
}
UNCERTAIN_WORDS = re.compile(
    r"不是|并非|没有|不确认|不认可|未确认|未收到|尚未|不确定|可能|大概|约|或|还是|累计|合计|总共|截至|"
    r"上批|上月|更正|改为|退货|\b(?:not|or|cumulative|total|uncertain|perhaps|return)\b",
    re.I,
)


def invalid_response():
    raise BusinessError("STATEMENT_AI_INVALID_RESPONSE", 503)


def strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("non-finite JSON value")


def read_findings(content, context):
    if not isinstance(content, str) or not content.strip():
        invalid_response()
    try:
        if len(content.encode("utf-8")) > 65536:
            invalid_response()
        body = json.loads(content, object_pairs_hook=strict_pairs, parse_constant=reject_constant)
    except ValueError, UnicodeError, RecursionError:
        invalid_response()
    if type(body) is not dict or set(body) != {"findings"}:
        invalid_response()
    findings = body["findings"]
    if type(findings) is not list or len(findings) > MAX_LINES:
        invalid_response()
    refs = {row["source_ref"] for row in context["lines"]}
    for row in findings:
        if type(row) is not dict or set(row) != FINDING_FIELDS:
            invalid_response()
        if row["source_ref"] is not None and (
            not isinstance(row["source_ref"], str) or row["source_ref"] not in refs
        ):
            invalid_response()
        if (
            not isinstance(row["kind"], str)
            or row["kind"] not in FINDING_KINDS
            or row["quantity_scope"] not in ("this_delivery", "cumulative", "unknown")
        ):
            invalid_response()
        for key, limit, empty in (
            ("quote", 500, False),
            ("reason", 500, False),
            ("question", 500, True),
        ):
            if (
                not isinstance(row[key], str)
                or len(row[key]) > limit
                or (not empty and not row[key].strip())
            ):
                invalid_response()
        if row["quote"] not in context["feedback"]["note"]:
            invalid_response()
        for key, limit in (("reported_quantity", 64), ("reported_unit", 80)):
            if row[key] is not None and (
                not isinstance(row[key], str) or not row[key] or len(row[key]) > limit
            ):
                invalid_response()
    return findings


def surrounding_clause(note, quote):
    # A partial quote must not hide a negation or a second source in the same sentence.
    if note.count(quote) != 1:
        return ""
    separators = "；;。\n!?！？"
    core = quote.rstrip(separators + " \t\r")
    if not core:
        return ""
    start = note.index(quote)
    stop = start + len(core)
    left = max(note.rfind(char, 0, start) for char in separators) + 1
    ends = [position for char in separators if (position := note.find(char, stop)) >= 0]
    # Keep this sentence's ending (including a question mark), never the next sentence.
    end = min(ends) + 1 if ends else len(note)
    while end < len(note) and note[end] in separators + " \t\r":
        end += 1
    return note[left:end]


def source_mentions(clause, lines):
    strong = set()
    for fields in (
        ("source_ref", "item_code", "item_name", "description"),
        ("external_document_number", "order_number"),
    ):
        markers = {}
        for line in lines:
            for field in fields:
                marker = (
                    line.get(field)
                    if field in {"source_ref", "external_document_number"}
                    else line["source"].get(field)
                )
                if marker and re.search(
                    r"(?<![\w-])" + re.escape(marker) + r"(?![A-Za-z0-9_-])", clause, re.I
                ):
                    markers.setdefault(marker, set()).add(line["source_ref"])
        if fields[0] == "source_ref":
            strong = set().union(*markers.values()) if markers else set()
        else:
            mentioned = set(strong)
            for matches in markers.values():
                # A shared document number may be disambiguated by an item code;
                # a document belonging only to other sources is a contradiction.
                if not strong or len(matches) == 1 or not (matches & strong):
                    mentioned.update(matches)
            return mentioned
    return strong


def explicit_source(clause, selected, lines):
    return source_mentions(clause, lines) == {selected}


RECEIPT_START = (
    r"(?:(?:本批|这批|本次|这次)\s*(?:实际)?(?:实收|收到|收货)(?:了)?\s*"
    r"|this\s+(?:batch|delivery)\s+(?:actually\s+)?received\s+)"
)


def receipt_quantity(row, clause, line):
    value, unit = row["reported_quantity"], row["reported_unit"]
    if (
        value is None
        or unit is None
        or row["quantity_scope"] != "this_delivery"
        or UNCERTAIN_WORDS.search(clause)
        or len(re.findall(RECEIPT_START, clause, re.I)) != 1
    ):
        return None
    try:
        reported = confirm_quantity(value, unit)
    except QuantityError:
        return None
    unit_policy = line["source"]["quantity_policy"]
    if (
        reported.policy.canonical_unit is None
        or reported.policy.canonical_unit != unit_policy["canonical_unit"]
    ):
        return None
    number = re.escape(value)
    unit_text = re.escape(unit)
    claim = RECEIPT_START + number + r"\s*" + unit_text + r"(?![A-Za-z0-9_.-])"
    if not re.search(claim, clause, re.I):
        return None
    return reported.value


def validate_findings(context, content):
    proposed = read_findings(content, context)
    lines = {line["source_ref"]: line for line in context["lines"]}
    duplicates = Counter(row["source_ref"] for row in proposed if row["source_ref"] is not None)
    note = context["feedback"]["note"]
    clauses = re.split(r"[；;。\n!?！？]", note)
    unbound_correction = bool(
        re.search(r"更正|改为|纠正|算错|应为|\b(?:correction|corrected|instead)\b", note, re.I)
    )
    unbound_receipt = any(
        re.search(RECEIPT_START, part, re.I) and not source_mentions(part, context["lines"])
        for part in clauses
    )
    findings = []
    for row in proposed:
        checked = row | {
            "comparison_quantity": None,
            "difference": None,
            "validation": "needs_confirmation",
            "can_review": False,
        }
        line = lines.get(row["source_ref"])
        clause = surrounding_clause(context["feedback"]["note"], row["quote"])
        explicit = bool(
            line
            and clause
            and not re.search(r"[?？]", clause)
            and not unbound_correction
            and not unbound_receipt
            and explicit_source(clause, row["source_ref"], context["lines"])
            and explicit_source(row["quote"], row["source_ref"], context["lines"])
            and sum(
                row["source_ref"] in source_mentions(part, context["lines"]) for part in clauses
            )
            == 1
        )
        if explicit and duplicates[row["source_ref"]] == 1:
            number = receipt_quantity(row, row["quote"], line)
            if receipt_quantity(row, clause, line) != number:
                number = None
            if row["kind"] == "quantity_difference" and number is not None:
                comparison = line["source"]["quantity"]
                difference = Decimal(comparison) - number
                checked.update(
                    comparison_quantity=comparison,
                    difference=canonical(difference),
                    validation="supported",
                    can_review=bool(line["can_review"] and difference > 0),
                )
            elif row["kind"] == "next_period" and (
                not UNCERTAIN_WORDS.search(clause)
                and not re.search(
                    r"待确认|确认中|核对|再确认|是否|吗|\b(?:pending|recheck)\b", clause, re.I
                )
                and re.search(r"确认|认可|没问题|\b(?:confirmed|agreed)\b", clause, re.I)
                and re.search(
                    r"(?:下月|下期|以后)\s*(?:再)?结|"
                    r"\bsettle(?:ment)?\b.*next\s+(?:month|period)|"
                    r"next\s+(?:month|period).*\bsettle(?:ment)?\b",
                    clause,
                    re.I,
                )
            ):
                checked["validation"] = "supported"
        if checked["validation"] != "supported" and row["kind"] in {
            "quantity_difference",
            "next_period",
            "no_issue",
        }:
            checked["kind"] = "needs_confirmation"
        findings.append(checked)
    covered = {row["source_ref"] for row in findings if row["source_ref"] is not None}
    return findings, sorted(set(lines) - covered)
