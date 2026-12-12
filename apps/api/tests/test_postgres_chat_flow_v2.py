"""Synthetic PostgreSQL proof for one-use, scoped mobile review receipts."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from factoryflow.kernel.contracts import Actor, BusinessError
from factoryflow.modules.customers.adapters.repository import CustomerRepository
from factoryflow.modules.customers.public import CustomerAccess
from factoryflow.modules.documents.adapters.local_store import LocalEvidenceStore
from factoryflow.modules.documents.adapters.repository import RevisionRepository
from factoryflow.modules.documents.adapters.source_repository import SourceRepository
from factoryflow.modules.documents.application.extraction import encode
from factoryflow.modules.documents.public import Documents
from factoryflow.modules.orders.adapters.chat_repository import ChatRepository
from factoryflow.modules.orders.adapters.repository import OrderRepository
from factoryflow.modules.orders.application.chat_orders import ChatOrders
from factoryflow.modules.orders.application.service import OrderWork
from factoryflow.platform.database import Journal, engine_for
from sqlalchemy import text
from test_postgres_orders import counts


@pytest.fixture
def chat(pg):
    engine = engine_for(pg.settings.database_url)
    store = LocalEvidenceStore(pg.objects)

    @contextmanager
    def transaction():
        with engine.begin() as conn:
            yield OrderWork(
                OrderRepository(conn),
                CustomerAccess(CustomerRepository(conn)),
                Documents(RevisionRepository(conn), store, SourceRepository(conn)),
                Journal(conn),
                chat=ChatRepository(conn),
            )

    try:
        yield ChatOrders(transaction, pg.runtime.extraction.detail)
    finally:
        engine.dispose()


def source(
    pg, *, number="SYN-MOBILE-001", unit="PCS", warnings=None, customer_labels="", quantity="12"
):
    uploaded = pg.runtime.extraction.upload(
        pg.actor,
        uuid4(),
        "synthetic-mobile.png",
        "image/png",
        b"\x89PNG\r\n\x1a\nsynthetic-" + uuid4().bytes,
    )
    trace = {
        "status": "ready",
        "pages": [{"text": "交期：2026-12-01\n" + customer_labels, "rows": []}],
        "candidate": {
            "order_number": number,
            "business_date": "2026-11-19",
            "currency": "CNY",
            "warnings": warnings or [],
            "lines": [
                {
                    "description": "Synthetic mobile part",
                    "quantity": quantity,
                    "unit": unit,
                    "source_unit_price": None,
                    "source_amount": None,
                }
            ],
        },
    }
    identifier = uuid4()
    with pg.owner.begin() as conn:
        SourceRepository(conn).add_run(
            {
                "id": identifier,
                "organization_id": pg.actor.organization_id,
                "source_id": UUID(uploaded["source_id"]),
                "actor_id": pg.actor.user_id,
                "status": "ready",
                "trace_hash": LocalEvidenceStore(pg.objects).put(encode(trace)),
            }
        )
    return identifier


def prepared(pg, chat, *, client="doubao", conversation_id="synthetic-conversation", **kwargs):
    return chat.prepare(
        pg.actor,
        extraction_id=source(pg, **kwargs),
        customer_id=pg.customer_id,
        client=client,
        conversation_id=conversation_id,
    )


_AUTHORITY = object()


def authorized(work, actor, approval, card):
    assert work.chat.conn.in_transaction()
    if approval is not _AUTHORITY:
        raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
    return {
        "event_id": "synthetic-human-event",
        "client": card["client"],
        "subject": str(actor.user_id),
        "receipt": "synthetic-human-replied-confirm",
    }


def confirm(pg, chat, card, **kwargs):
    return chat.confirm(
        pg.actor,
        card["prepared_id"],
        card["sha256"],
        _AUTHORITY,
        validate_approval=authorized,
        client=card["client"],
        conversation_id=card["conversation_id"],
        **kwargs,
    )


def test_reuse_has_no_writes_one_use_receipt_and_revision_inherits_evidence(pg, chat):
    card = prepared(pg, chat)
    assert card["ready"]
    snapshot = counts(pg)
    repeated = chat.prepare(
        pg.actor,
        extraction_id=card["extraction_id"],
        customer_id=pg.customer_id,
        client=card["client"],
        conversation_id=card["conversation_id"],
    )
    assert repeated == card
    assert counts(pg) == snapshot
    result = confirm(pg, chat, card)
    snapshot = counts(pg)
    with pytest.raises(BusinessError, match="CHAT_ALREADY_CONFIRMED"):
        confirm(pg, chat, card)
    assert counts(pg) == snapshot
    assert (
        chat.confirmation(
            pg.actor,
            card["prepared_id"],
            client=card["client"],
            conversation_id=card["conversation_id"],
        )["command_result"]
        == result
    )
    recent = chat.recent(pg.actor)["items"]
    assert recent == [
        {**result, "order_number": "SYN-MOBILE-001", "customer_name": "Synthetic Customer"}
    ]
    evidence = pg.runtime.orders.evidence(pg.actor, UUID(result["revision_id"]))["content"]
    mobile = evidence["mobile_confirmation"]
    assert mobile["card_text"] == card["text"]
    assert mobile["card_sha256"] == hashlib.sha256(card["text"].encode()).hexdigest()
    assert evidence["order"]["business_date"] == "2026-11-19"
    assert '交期："2026-12-01"' in mobile["card_text"]
    assert evidence["source"]["source_id"] == card["source_id"]
    revised = pg.runtime.orders.revise(
        pg.actor,
        uuid4(),
        UUID(result["order_id"]),
        1,
        card["order"],
        "Synthetic correction",
    )
    next_evidence = pg.runtime.orders.evidence(pg.actor, UUID(revised["revision_id"]))["content"]
    assert next_evidence["mobile_confirmation"] == mobile
    assert next_evidence["source"] == evidence["source"]
    with pg.owner.connect() as conn:
        rows = conn.execute(
            text("SELECT command_type,payload_hash FROM command_results WHERE idempotency_key=:id"),
            {"id": UUID(card["prepared_id"])},
        ).all()
    assert {r[0] for r in rows} == {"chat.prepare", "order.confirm", "chat.confirm"}
    assert len({r[1] for r in rows}) == 3


def test_reprepare_invalidates_previous_but_rejects_wrong_actor_or_conversation(pg, chat):
    old = prepared(pg, chat)
    other = pg.runtime.identity.add_user(
        pg.actor, "synthetic-other", "Synthetic-Password-42", "operator"
    )
    for actor, conversation in [(other, old["conversation_id"]), (pg.actor, "other-conversation")]:
        with pytest.raises(BusinessError, match="CHAT_PREPARED_NOT_FOUND"):
            chat.prepare(
                actor,
                extraction_id=old["extraction_id"],
                previous_id=old["prepared_id"],
                client=old["client"],
                conversation_id=conversation,
            )
    new = chat.prepare(
        pg.actor,
        extraction_id=old["extraction_id"],
        previous_id=old["prepared_id"],
        changes={"lines": [{**old["order"]["lines"][0], "quantity": "13"}]},
        client=old["client"],
        conversation_id=old["conversation_id"],
    )
    assert new["prepared_id"] != old["prepared_id"]
    with pytest.raises(BusinessError, match="CHAT_SUPERSEDED"):
        confirm(pg, chat, old)
    confirm(pg, chat, new)


def test_same_source_distinct_clients_conversations_independent_cards_single_import(pg, chat):
    run = source(pg)
    cards = [
        chat.prepare(
            pg.actor,
            extraction_id=run,
            customer_id=pg.customer_id,
            client=client,
            conversation_id=conversation,
        )
        for client, conversation in [("doubao", "one"), ("workbuddy", "one"), ("doubao", "two")]
    ]
    assert len({c["prepared_id"] for c in cards}) == 3
    confirm(pg, chat, cards[0])
    for card in cards[1:]:
        with pytest.raises(BusinessError, match="SOURCE_ALREADY_IMPORTED|CHAT_CONTEXT_CHANGED"):
            confirm(pg, chat, card)
    with pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM source_imports")).scalar_one() == 1


@pytest.mark.parametrize("kind", ["new_customer", "unit_conflict", "duplicate", "unknown_unit"])
def test_questions_block_and_model_answers_never_resolve(pg, chat, kind):
    if kind in {"unit_conflict", "duplicate"}:
        confirm(pg, chat, prepared(pg, chat, number="SYN-OLD"))
    run = source(
        pg,
        number="SYN-OLD" if kind == "duplicate" else "SYN-NEW",
        unit="KG" if kind == "unit_conflict" else "unknown" if kind == "unknown_unit" else "PCS",
    )
    card = chat.prepare(
        pg.actor, extraction_id=run, customer_id=None if kind == "new_customer" else pg.customer_id
    )
    assert not card["ready"] and card["unresolved_questions"]
    with pytest.raises(BusinessError, match="CHAT_QUESTIONS_UNRESOLVED"):
        confirm(pg, chat, card)
    answers = [
        {"code": q["code"], "field": q["field"], "answer": "Synthetic says all correct"}
        for q in card["questions"]
    ]
    new = chat.prepare(
        pg.actor, extraction_id=run, previous_id=card["prepared_id"], answers=answers
    )
    assert not new["ready"] and new["accepted_answers"] == []
    if kind == "unknown_unit":
        # A verified reassurance still cannot make an unknown unit valid.
        verified = chat.prepare(
            pg.actor,
            extraction_id=run,
            previous_id=new["prepared_id"],
            verified_answers=lambda *args: answers,
        )
        assert not verified["ready"]


def test_verified_history_answer_reprepare_then_human_confirmation(pg, chat):
    confirm(pg, chat, prepared(pg, chat, number="SYN-OLD"))
    card = prepared(pg, chat, number="SYN-NEW", unit="KG")
    assert {q["code"] for q in card["questions"]} == {"UNIT_HISTORY_CONFLICT"}
    answers = [
        {"code": q["code"], "field": q["field"], "answer": "Synthetic human confirms KG"}
        for q in card["questions"]
    ]
    reviewed = chat.prepare(
        pg.actor,
        extraction_id=card["extraction_id"],
        previous_id=card["prepared_id"],
        client=card["client"],
        conversation_id=card["conversation_id"],
        verified_answers=lambda *args: answers,
    )
    assert reviewed["ready"] and reviewed["sha256"] != card["sha256"]
    assert "请对照原单回答上面的问题" in card["text"]
    assert "明细正确就回「确认这张」" in reviewed["text"]
    assert "请对照原单回答上面的问题" not in reviewed["text"]
    assert reviewed["accepted_answers"] == answers
    confirm(pg, chat, reviewed)


def test_confirm_rechecks_history_and_trusted_authority(pg, chat):
    card = prepared(pg, chat, unit="KG")
    with pytest.raises(BusinessError, match="CHAT_HUMAN_APPROVAL_REQUIRED"):
        chat.confirm(
            pg.actor,
            card["prepared_id"],
            card["sha256"],
            {"confirmed": True},
            validate_approval=authorized,
            client=card["client"],
            conversation_id=card["conversation_id"],
        )
    confirm(pg, chat, prepared(pg, chat, number="SYN-OTHER", unit="PCS"))
    with pytest.raises(BusinessError, match="CHAT_CONTEXT_CHANGED"):
        confirm(pg, chat, card)


def test_tampered_and_exact_expiry_boundary_rejected(pg, chat, monkeypatch):
    card = prepared(pg, chat)
    with pytest.raises(BusinessError, match="CHAT_CARD_MISMATCH"):
        chat.confirm(
            pg.actor,
            card["prepared_id"],
            "0" * 64,
            _AUTHORITY,
            validate_approval=authorized,
            client=card["client"],
            conversation_id=card["conversation_id"],
        )
    from datetime import datetime

    monkeypatch.setattr(
        ChatRepository, "now", lambda self: datetime.fromisoformat(card["expires_at"])
    )
    with pytest.raises(BusinessError, match="CHAT_PREPARED_EXPIRED"):
        confirm(pg, chat, card)


def test_expiry_uses_database_clock_without_mutating_receipt(pg, chat, monkeypatch):
    real_now = ChatRepository.now
    with monkeypatch.context() as patch:
        patch.setattr(ChatRepository, "now", lambda self: real_now(self) - timedelta(minutes=31))
        card = prepared(pg, chat)
    with pytest.raises(BusinessError, match="CHAT_PREPARED_EXPIRED"):
        confirm(pg, chat, card)


def test_failed_receipt_rolls_back_order_source_and_both_journals(pg, chat, monkeypatch):
    card = prepared(pg, chat)
    snapshot = counts(pg)
    original = ChatRepository.save

    def fail(self, actor, command, key, payload, result):
        if command == "chat.confirm":
            raise BusinessError("SYNTHETIC_RECEIPT_FAILURE", 503)
        return original(self, actor, command, key, payload, result)

    with monkeypatch.context() as patch:
        patch.setattr(ChatRepository, "save", fail)
        with pytest.raises(BusinessError, match="SYNTHETIC_RECEIPT_FAILURE"):
            confirm(pg, chat, card)
    assert counts(pg) == snapshot
    assert (
        chat.confirmation(
            pg.actor,
            card["prepared_id"],
            client=card["client"],
            conversation_id=card["conversation_id"],
        )["outcome"]
        == "unknown"
    )
    confirm(pg, chat, card)


def test_concurrent_confirmation_one_write_and_explicit_rejection(pg, chat):
    card = prepared(pg, chat)

    def attempt():
        try:
            return confirm(pg, chat, card)
        except BusinessError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sum(isinstance(r, dict) for r in results) == 1
    assert "CHAT_ALREADY_CONFIRMED" in results
    with pg.owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"resolved": True},
        {"material_choices": []},
        {"lines": [{"quantity": "2", "resolved": True}]},
    ],
)
def test_corrections_are_strict_whitelist(pg, chat, changes):
    with pytest.raises(BusinessError, match="INVALID_INPUT"):
        chat.prepare(
            pg.actor, extraction_id=source(pg), customer_id=pg.customer_id, changes=changes
        )


def test_other_organization_receipt_and_prepared_are_invisible(pg, chat):
    card = prepared(pg, chat)
    other = Actor(uuid4(), uuid4(), "synthetic-foreign", "operator")
    with pytest.raises(BusinessError, match="CHAT_PREPARED_NOT_FOUND"):
        chat.confirmation(
            other,
            card["prepared_id"],
            client=card["client"],
            conversation_id=card["conversation_id"],
        )
    assert chat.recent(other) == {"items": []}


@pytest.mark.parametrize(
    "labels,matched",
    [
        ("客户名称：Synthetic Customer", True),
        ("Customer Name: Synthetic Customer", True),
        ("客户名称：Synthetic Cust", False),
        ("客户名称：Synthetic Customer\n客户名称：Another Synthetic Customer", False),
    ],
)
def test_original_explicit_unique_customer_name_exact_match(pg, chat, labels, matched):
    card = chat.prepare(pg.actor, extraction_id=source(pg, customer_labels=labels))
    assert card["ready"] is matched
    assert card["order"]["customer_id"] == (pg.customer_id if matched else None)


def test_different_number_same_customer_same_pending_lines_is_blocked(pg, chat):
    confirm(pg, chat, prepared(pg, chat, number="SYN-ORIGINAL"))
    card = prepared(pg, chat, number="SYN-DIFFERENT-NUMBER")
    assert "POSSIBLE_DUPLICATE" in {q["code"] for q in card["unresolved_questions"]}
    assert not card["ready"]
    with pytest.raises(BusinessError, match="CHAT_QUESTIONS_UNRESOLVED"):
        confirm(pg, chat, card)


def test_explicit_customer_cannot_silently_override_original_identity(pg, chat):
    card = chat.prepare(
        pg.actor,
        extraction_id=source(pg, customer_labels="客户名称：Synthetic Other"),
        customer_id=pg.customer_id,
    )
    assert not card["ready"]
    assert "CUSTOMER_IDENTITY_MISMATCH" in {q["code"] for q in card["unresolved_questions"]}


def correction_case(pg, chat, kind):
    run = source(
        pg,
        unit="unknown" if kind == "unit" else "PCS",
        quantity="??" if kind == "quantity" else "12",
    )
    old = chat.prepare(
        pg.actor, extraction_id=run, customer_id=None if kind == "customer" else pg.customer_id
    )
    edits = {}
    if kind == "unit":
        edits["lines"] = [{**old["order"]["lines"][0], "unit": "PCS"}]
    elif kind == "quantity":
        edits["lines"] = [{**old["order"]["lines"][0], "quantity": "12"}]
    return old, edits


@pytest.mark.parametrize("kind", ["unit", "quantity", "customer"])
@pytest.mark.parametrize("omit_previous", [False, True])
def test_legal_correction_replaces_stale_question_but_still_needs_approval(
    pg,
    chat,
    kind,
    omit_previous,
):
    old, edits = correction_case(pg, chat, kind)
    corrected = chat.prepare(
        pg.actor,
        extraction_id=old["extraction_id"],
        customer_id=pg.customer_id,
        changes=edits,
        previous_id=None if omit_previous else old["prepared_id"],
    )
    assert corrected["ready"] and corrected["unresolved_questions"] == []
    assert "明细正确就回「确认这张」" in corrected["text"]
    with pytest.raises(BusinessError, match="CHAT_HUMAN_APPROVAL_REQUIRED"):
        chat.confirm(
            pg.actor,
            corrected["prepared_id"],
            corrected["sha256"],
            None,
            validate_approval=authorized,
        )
    # An omitted-previous retry retrieves this same corrected, unconfirmed card.
    repeated = chat.prepare(
        pg.actor, extraction_id=old["extraction_id"], customer_id=pg.customer_id, changes=edits
    )
    assert repeated["prepared_id"] == corrected["prepared_id"]
    assert repeated["unresolved_questions"] == corrected["unresolved_questions"]


@pytest.mark.parametrize("kind", ["unit", "quantity", "customer"])
def test_trusted_exact_old_question_answer_allows_correction_but_requires_new_approval(
    pg, chat, kind
):
    old, edits = correction_case(pg, chat, kind)
    answers = [
        {
            "code": q["code"],
            "field": q["field"],
            "answer": "Synthetic human corrects customer to Synthetic Customer, quantity 12 PCS",
        }
        for q in old["unresolved_questions"]
    ]

    def verified(work, actor, previous):
        assert previous["prepared_id"] == old["prepared_id"]
        return answers

    new = chat.prepare(
        pg.actor,
        extraction_id=old["extraction_id"],
        customer_id=pg.customer_id,
        changes=edits,
        previous_id=old["prepared_id"],
        verified_answers=verified,
    )
    assert new["ready"] and new["accepted_answers"] == answers
    assert new["prepared_id"] != old["prepared_id"]
    assert new["sha256"] != old["sha256"]
    assert "Synthetic human corrects" in new["text"]
    with pytest.raises(BusinessError, match="CHAT_SUPERSEDED"):
        confirm(pg, chat, old)

    # A proof bound to the old displayed card cannot authorize the new card.
    def old_approval(work, actor, approval, displayed):
        if displayed["prepared_id"] != old["prepared_id"]:
            raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
        return authorized(work, actor, approval, displayed)

    with pytest.raises(BusinessError, match="CHAT_HUMAN_APPROVAL_REQUIRED"):
        chat.confirm(
            pg.actor, new["prepared_id"], new["sha256"], _AUTHORITY, validate_approval=old_approval
        )
    confirm(pg, chat, new)


def test_verified_answer_cannot_be_reassigned_to_another_field(pg, chat):
    old, edits = correction_case(pg, chat, "unit")
    with pytest.raises(BusinessError, match="INVALID_INPUT"):
        chat.prepare(
            pg.actor,
            extraction_id=old["extraction_id"],
            customer_id=pg.customer_id,
            changes=edits,
            previous_id=old["prepared_id"],
            verified_answers=lambda *args: [
                {
                    "code": "UNIT_UNKNOWN",
                    "field": "lines.0.quantity",
                    "answer": "Synthetic human says 12",
                }
            ],
        )
    # A legal unit correction resolves its field; source coverage needs its own verified answer.
    run = source(pg, unit="unknown", warnings=["synthetic-page-warning"])
    card = chat.prepare(pg.actor, extraction_id=run, customer_id=pg.customer_id)
    corrected = chat.prepare(
        pg.actor,
        extraction_id=run,
        previous_id=card["prepared_id"],
        changes={"lines": [{**card["order"]["lines"][0], "unit": "PCS"}]},
        verified_answers=lambda *args: [
            {
                "code": "SOURCE_COVERAGE",
                "field": "extraction",
                "answer": "Synthetic human checked all pages",
            }
        ],
    )
    assert corrected["ready"]
    assert corrected["unresolved_questions"] == []


def test_expiry_reissues_card_preserving_unanswered_problem_and_clean_retry(pg, chat, monkeypatch):
    real_now = ChatRepository.now
    with monkeypatch.context() as patch:
        patch.setattr(ChatRepository, "now", lambda self: real_now(self) - timedelta(minutes=31))
        old, edits = correction_case(pg, chat, "unit")
        clean = prepared(pg, chat)
    blocked = chat.prepare(pg.actor, extraction_id=old["extraction_id"], customer_id=pg.customer_id)
    assert blocked["prepared_id"] != old["prepared_id"]
    assert not blocked["ready"]
    assert "UNIT_UNKNOWN" in {q["code"] for q in blocked["unresolved_questions"]}
    fresh = chat.prepare(
        pg.actor,
        extraction_id=clean["extraction_id"],
        customer_id=pg.customer_id,
        client=clean["client"],
        conversation_id=clean["conversation_id"],
    )
    assert fresh["prepared_id"] != clean["prepared_id"] and fresh["ready"]
    again = chat.prepare(
        pg.actor,
        extraction_id=clean["extraction_id"],
        customer_id=pg.customer_id,
        client=clean["client"],
        conversation_id=clean["conversation_id"],
    )
    assert again == fresh


def test_original_first_rejects_unbound_answers_without_writing_a_card(pg, chat):
    run = source(pg, customer_labels="客户名称：Synthetic Customer")
    for overrides in [
        {"answers": [{"code": "UNIT_UNKNOWN", "field": "lines.0.unit", "answer": "PCS"}]},
    ]:
        with pytest.raises(BusinessError, match="CHAT_PREPARE_ORIGINAL_FIRST"):
            chat.prepare(pg.actor, extraction_id=run, original_first=True, **overrides)
    clean = chat.prepare(pg.actor, extraction_id=run, original_first=True)
    assert clean["ready"] and clean["order"]["order_number"] == "SYN-MOBILE-001"
    assert chat.prepare(pg.actor, extraction_id=run, original_first=True) == clean
    corrected = chat.prepare(
        pg.actor, extraction_id=run, original_first=True, changes={"order_number": "SYN-CORRECTED"}
    )
    assert corrected["prepared_id"] != clean["prepared_id"]
    assert corrected["order"]["order_number"] == "SYN-CORRECTED"


def test_legacy_numeric_correction_clears_only_corrected_question(pg, chat):
    run = source(pg, quantity="bad", warnings=["synthetic-page-warning"])
    first = chat.prepare(pg.actor, extraction_id=run, customer_id=pg.customer_id)
    corrected = chat.prepare(
        pg.actor,
        extraction_id=run,
        previous_id=first["prepared_id"],
        changes={"lines": [{**first["order"]["lines"][0], "quantity": "24"}]},
    )
    assert "QUANTITY_UNCERTAIN" not in {q["code"] for q in corrected["unresolved_questions"]}
    assert "ORDER_INPUT_INVALID" not in {q["code"] for q in corrected["unresolved_questions"]}
    assert "SOURCE_COVERAGE" in {q["code"] for q in corrected["unresolved_questions"]}
    assert not corrected["ready"]
    assert chat.prepare(pg.actor, extraction_id=run) == corrected
    assert pg.runtime.extraction.detail(pg.actor, run)["candidate"]["lines"][0]["quantity"] == "bad"


def test_corrected_customer_identity_clears_stale_mismatch(pg, chat):
    run = source(pg, customer_labels="客户名称：Synthetic Other")
    old = chat.prepare(pg.actor, extraction_id=run, customer_id=pg.customer_id)
    assert "CUSTOMER_IDENTITY_MISMATCH" in {q["code"] for q in old["unresolved_questions"]}
    customer = pg.api.command("/api/v1/customers", {"full_name": "Synthetic Other"})
    assert customer.status_code == 200, customer.text
    corrected = chat.prepare(
        pg.actor,
        extraction_id=run,
        customer_id=customer.json()["id"],
        previous_id=old["prepared_id"],
    )
    assert corrected["ready"] and corrected["unresolved_questions"] == []
