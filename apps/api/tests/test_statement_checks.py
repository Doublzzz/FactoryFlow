"""Synthetic checks are read-only suggestions bound to one exact fact snapshot."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest
from factoryflow.bootstrap import create_app
from factoryflow.kernel.contracts import Actor, BusinessError


def uid(number):
    return f"00000000-0000-0000-0000-{number:012d}"


def statement_fixture():
    lines = []
    for index, (code, quantity) in enumerate((("SYN-A", "10"), ("SYN-B", "20"), ("SYN-C", "5")), 1):
        source = {
            "delivery_id": uid(20),
            "order_line_id": uid(30 + index),
            "order_id": uid(10),
            "revision_id": uid(11),
            "customer_id": uid(3),
            "delivery_date": "2026-10-08",
            "order_number": "SYN-CHECK-001",
            "line_number": index,
            "description": f"Synthetic {code}",
            "item_code": code,
            "item_name": f"合成零件 {code}",
            "specification": "合成规格",
            "quantity": quantity,
            "source_unit": "PCS",
            "canonical_unit": "PCS",
            "quantity_policy": {
                "mode": "INTEGER_ONLY",
                "canonical_unit": "PCS",
                "warning_codes": [],
                "version": "unit-policy-v1",
            },
            "source_unit_price": None,
            "source_amount": None,
            "currency": "CNY",
        }
        lines.append(
            {
                "delivery_id": source["delivery_id"],
                "order_line_id": source["order_line_id"],
                "quantity": quantity,
                "unit_price": "2.50" if index == 1 else "1" if index == 2 else None,
                "status": "included",
                "source": source,
                "external_document_number": "SYN-SEND-001",
            }
        )
    return {
        "id": uid(4),
        "customer_id": uid(3),
        "customer_name": "示例客户 A",
        "version": 1,
        "status": "draft",
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "currency": "CNY",
        "lines": lines,
        "settlement_lines": [],
        "calculation": {
            "line_amounts": ["25.00", "20.00", None],
            "priced_subtotal": "45.00",
            "tax_base": None,
            "tax_amount": None,
            "total": None,
            "warnings": ["MISSING_PRICE"],
        },
    }


def feedback_fixture():
    return {
        "id": uid(5),
        "statement_id": uid(4),
        "customer_id": uid(3),
        "statement_version": 1,
        "kind": "feedback",
        "occurred_on": "2026-10-10",
        "note": (
            "SYN-A 这批实收 8 PCS，差 2 PCS 先核实；"
            "SYN-B 这 20 PCS、单价 1 CNY 确认，下月结；"
            "SYN-C 你们记 5 PCS，我们记 5 KG，单位还要问仓库。"
        ),
        "object_hash": None,
        "person": "Synthetic contact",
        "actor_id": uid(2),
    }


class CheckStore:
    def __init__(self):
        self.statement = statement_fixture()
        self.feedback = feedback_fixture()
        self.related = {key: [] for key in ("approvals", "reviews", "allocations", "transfers")}
        self.actor = Actor(UUID(uid(1)), UUID(uid(2)), "synthetic-operator", "operator")
        self.active = False

    @contextmanager
    def read(self):
        assert not self.active
        self.active = True
        try:
            yield SimpleNamespace(
                statements=SimpleNamespace(
                    get=lambda actor, identifier, **kwargs: deepcopy(self.statement)
                ),
                lifecycle=SimpleNamespace(
                    get=lambda actor, kind, identifier: deepcopy(self.feedback),
                    check_feedback_page=lambda actor, statement, cursor, limit: {
                        "items": [deepcopy(self.feedback)],
                        "next_cursor": None,
                    },
                    check_related=lambda actor, customer, keys: deepcopy(self.related),
                ),
            )
        finally:
            self.active = False

    def service(self, **kwargs):
        from factoryflow.modules.statements.application.checks import StatementChecks

        return StatementChecks(self.read, **kwargs)

    def context(self):
        return self.service().context(self.actor, uid(4), uid(5))


def test_check_endpoints_have_explicit_contracts():
    paths = create_app().openapi()["paths"]
    assert "/api/v1/statements/{statement_id}/check-context" in paths
    assert "/api/v1/statements/{statement_id}/ai-check" in paths


def test_feedback_page_excludes_contact_actor_and_object_information():
    store = CheckStore()
    result = store.service().context(store.actor, uid(4))
    assert result["kind"] == "feedback_choices" and result["complete"]
    assert result["items"][0]["id"] == uid(5)
    assert not {"person", "actor_id", "object_hash"} & result["items"][0].keys()


def test_context_digest_is_stable_and_quantities_keep_their_meaning():
    store = CheckStore()
    first, second = store.context(), store.context()
    assert first["context_digest"] == second["context_digest"]
    assert len(first["context_digest"]) == 64
    assert first["lines"][0]["source"]["quantity"] == "10"
    assert first["lines"][0]["draft_quantity"] == "10"
    assert first["lines"][0]["can_review"] is True
    assert first["calculation"]["total"] is None
    assert "person" not in first["feedback"]


def test_context_excludes_unselected_reply_text_and_unkeyed_amount_arrays():
    store = CheckStore()
    store.related["reviews"] = [
        {
            "id": uid(100),
            "statement_id": uid(98),
            "delivery_id": uid(20),
            "order_line_id": uid(31),
            "quantity": "2",
            "remaining_quantity": "1",
            "version": 1,
            "reason": "An earlier customer reply that was not selected",
        }
    ]
    result = store.context()
    assert "reason" not in result["lines"][0]["reviews"][0]
    assert "line_amounts" not in result["calculation"]
    assert result["calculation"]["priced_subtotal"] == "45.00"


def test_feedback_must_belong_to_this_statement_and_customer():
    for field in ("statement_id", "customer_id"):
        store = CheckStore()
        store.feedback[field] = uid(999)
        with pytest.raises(BusinessError, match="STATEMENT_EVIDENCE_MISMATCH"):
            store.context()


def test_sent_evidence_cannot_be_used_as_customer_feedback():
    store = CheckStore()
    store.feedback["kind"] = "sent"
    with pytest.raises(BusinessError, match="STATEMENT_EVIDENCE_MISMATCH"):
        store.context()


def test_old_feedback_formal_and_processed_lines_have_no_review_shortcut():
    store = CheckStore()
    store.statement["version"] = 2
    assert not store.context()["feedback_current"]
    assert all(not row["can_review"] for row in store.context()["lines"])
    store.statement["version"] = 1
    store.statement["status"] = "confirmed"
    assert all(not row["can_review"] for row in store.context()["lines"])
    store.statement["status"] = "draft"
    store.related["reviews"] = [
        {
            "id": uid(100),
            "statement_id": uid(98),
            "delivery_id": uid(20),
            "order_line_id": uid(31),
            "quantity": "2",
            "remaining_quantity": "1",
            "version": 1,
            "reason": "Synthetic previous review",
        }
    ]
    current = store.context()
    assert current["lines"][0]["reviews"][0]["remaining_quantity"] == "1"
    assert current["lines"][0]["can_review"] is False
    assert current["lines"][1]["can_review"] is True


def test_digest_changes_when_related_review_balance_changes_without_head_version():
    store = CheckStore()
    store.related["reviews"] = [
        {
            "id": uid(100),
            "statement_id": uid(98),
            "delivery_id": uid(20),
            "order_line_id": uid(31),
            "quantity": "2",
            "remaining_quantity": "2",
            "version": 1,
            "reason": "Synthetic previous review",
        }
    ]
    before = store.context()
    store.related["reviews"][0]["remaining_quantity"] = "1"
    after = store.context()
    assert before["statement"]["version"] == after["statement"]["version"]
    assert before["context_digest"] != after["context_digest"]


def test_context_limit_never_silently_truncates():
    store = CheckStore()
    store.statement["lines"] = [deepcopy(store.statement["lines"][0]) for _ in range(101)]
    with pytest.raises(BusinessError, match="STATEMENT_CHECK_TOO_LARGE"):
        store.context()
    store = CheckStore()
    store.feedback["note"] = "x" * 501
    with pytest.raises(BusinessError, match="STATEMENT_CHECK_TOO_LARGE"):
        store.context()
    store = CheckStore()
    store.statement["lines"][0]["source"]["specification"] = "x" * (128 * 1024)
    with pytest.raises(BusinessError, match="STATEMENT_CHECK_TOO_LARGE"):
        store.context()


def test_attachment_only_is_explicit_and_never_looks_fully_checked():
    store = CheckStore()
    store.feedback.update(note="", object_hash="a" * 64)
    result = store.context()
    assert result["feedback"]["has_attachment"]
    assert not result["feedback"]["has_text"]
    assert "ATTACHMENT_NOT_READ" in result["limitations"]
    assert "NO_TEXT" in result["limitations"]
    assert not any(row["can_review"] for row in result["lines"])
