"""Synthetic HTTP/real PostgreSQL dual reading contract; OCR alone is stubbed."""

import copy
import hashlib
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from test_chat_http_v2 import IMAGE, SCOPE, confirm, observe, rejected
from test_chat_http_v2 import web as web  # noqa: F401 - shared real HTTP fixture


@pytest.fixture
def dual(web, monkeypatch, request):
    # The shared fixture already prepared its own legacy source. A distinct original
    # proves dual reading is submitted before this source's first FF card.
    image = IMAGE + b"synthetic-independent-dual-original"
    candidate = copy.deepcopy(web.candidate)
    candidate.update(customer_name="Synthetic Customer", due_date="2026-12-01")
    local_price = getattr(request, "param", "2.50")
    candidate["lines"][0]["source_unit_price"] = local_price
    web.candidate.clear()
    web.candidate.update(candidate)

    def extract(content, media_type):
        assert content == image and media_type == "image/png"
        return {
            "status": "ready",
            "error_code": None,
            "pages": [
                {
                    "number": 1,
                    "width": 1,
                    "height": 1,
                    "text": "客户名称：Synthetic Customer\n交期：2026-12-01",
                    "rows": [f"Synthetic part 12 PCS {local_price}"],
                }
            ],
        }

    monkeypatch.setattr(
        web.pg.app.state.services.extraction, "extractor", SimpleNamespace(extract=extract)
    )
    response = web.call(
        "POST",
        "/originals",
        content=image,
        headers={
            "X-Filename": "synthetic-dual.png",
            "Content-Type": "image/png",
            "X-Content-Sha256": hashlib.sha256(image).hexdigest(),
        },
    )
    assert response.status_code == 200, response.text
    web.original = response.json()
    web.reading = {k: copy.deepcopy(v) for k, v in candidate.items() if k != "warnings"}
    for line in web.reading["lines"]:
        line.pop("source_amount", None)
    return web


def prepare(dual, reading=True, **changes):
    payload = {**SCOPE, "extraction_id": dual.original["extraction_id"], **changes}
    if reading is True:
        payload["agent_reading"] = copy.deepcopy(dual.reading)
    elif reading is not None:
        payload["agent_reading"] = reading
    return dual.call("POST", "/prepare", json=payload)


def card(dual, **changes):
    response = prepare(dual, **changes)
    assert response.status_code == 200, response.text
    dual.card = response.json()
    return dual.card


def count_orders(dual):
    with dual.pg.owner.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM orders")).scalar_one()


def test_equal_totals_name_only_the_merged_printed_deliveries_until_corrected(dual):
    combined = dict(
        dual.reading["lines"][0], item_code="SYN-PAIR", quantity="600", source_unit_price="2.18375"
    )
    dual.reading.update(
        lines=[combined],
        printed_total_quantity="600",
        printed_total_amount="1310.25",
        printed_line_count=2,
        printed_rows=[
            dict(ordinal=1, item_code="SYN-PAIR", quantity="360", due_date="2026-11-12"),
            dict(ordinal=2, item_code="SYN-PAIR", quantity="240", due_date="2026-11-15"),
        ],
    )
    first = card(dual)
    assert [q["code"] for q in first["unresolved_questions"]] == ["PRINTED_ROW_STRUCTURE"]
    assert "原单第 1、2 行的交期分笔" in first["unresolved_questions"][0]["prompt"]
    assert not first["ready"] and count_orders(dual) == 0

    corrected = [dict(first["order"]["lines"][0], quantity=q) for q in ("360", "240")]
    revised = card(
        dual, reading=None, previous_id=first["prepared_id"], changes={"lines": corrected}
    )
    assert revised["ready"] and revised["unresolved_questions"] == []
    assert count_orders(dual) == 0
    assert observe(dual).status_code == 200
    assert confirm(dual).status_code == 200 and count_orders(dual) == 1


def history(
    dual,
    code,
    *,
    customer_id=None,
    unit="PCS",
    quantity="13",
    description="Synthetic historical part",
):
    return dual.pg.runtime.orders.confirm(
        dual.pg.actor,
        uuid4(),
        {
            "customer_id": customer_id or dual.pg.customer_id,
            "order_number": "SYN-HISTORY-" + uuid4().hex,
            "business_date": "2026-11-19",
            "currency": "CNY",
            "lines": [
                {"item_code": code, "description": description, "quantity": quantity, "unit": unit}
            ],
        },
    )


def dash_readings(dual):
    from factoryflow.modules.documents.adapters.local_store import LocalEvidenceStore
    from factoryflow.modules.documents.adapters.source_repository import SourceRepository
    from factoryflow.modules.documents.application.extraction import encode

    trace = dual.pg.runtime.extraction.detail(dual.pg.actor, UUID(dual.original["extraction_id"]))
    trace = {key: trace[key] for key in ("status", "pages", "candidate")}
    trace["candidate"]["lines"][0].update(item_code="A 一 201", item_name="Synthetic part")
    trace["candidate"]["lines"][0]["description"] = "A 一 201 Synthetic part"
    identifier = uuid4()
    with dual.pg.owner.begin() as conn:
        SourceRepository(conn).add_run(
            {
                "id": identifier,
                "organization_id": dual.pg.actor.organization_id,
                "source_id": UUID(dual.original["source_id"]),
                "actor_id": dual.pg.actor.user_id,
                "status": "ready",
                "trace_hash": LocalEvidenceStore(dual.pg.objects).put(encode(trace)),
            }
        )
    dual.original["extraction_id"] = str(identifier)
    dual.reading["lines"][0].update(item_code="A-201", item_name="Synthetic part")
    dual.reading["lines"][0]["description"] = "A-201 Synthetic part"


def test_dash_card_without_history_uses_canonical_code_and_rebuilt_description(dual):
    dash_readings(dual)
    first = card(dual)
    assert first["ready"], first["questions"]
    assert first["order"]["lines"][0]["item_code"] == "A-201"
    assert first["order"]["lines"][0]["description"] == "A-201 Synthetic part"
    assert first["dual_read"]["local_reading"]["lines"][0]["item_code"] == "A 一 201"


def test_dash_history_is_customer_scoped_explicit_active_and_preserves_human_edit(dual):
    other = dual.pg.api.command("/api/v1/customers", {"full_name": "Synthetic Other"}).json()["id"]
    history(dual, "A-201", customer_id=other)
    history(dual, None, description="A-201")
    inactive = history(dual, "A-201")
    response = dual.pg.api.command(
        f"/api/v1/orders/{inactive['order_id']}/delete",
        {"expected_version": 1, "reason": "Synthetic inactive"},
    )
    assert response.status_code == 200, response.text
    history(dual, "A—201")
    dash_readings(dual)
    first = card(dual)
    assert first["order"]["lines"][0]["item_code"] == "A—201"
    assert first["dual_read"]["historical_item_codes"] == {"A-201": "A—201"}
    lines = copy.deepcopy(first["order"]["lines"])
    lines[0]["item_code"] = "A–201"
    revised = card(dual, reading=None, previous_id=first["prepared_id"], changes={"lines": lines})
    assert revised["order"]["lines"][0]["item_code"] == "A–201"
    assert revised["order"]["lines"][0]["description"] == "A–201 Synthetic part"
    history(dual, "A-201")
    refreshed = card(dual, reading=None)
    assert refreshed["order"] == revised["order"]


def test_dash_history_ambiguous_variants_choose_actual_then_prefer_exact_canonical(dual):
    history(dual, "A—201")
    history(dual, "A－201")
    dash_readings(dual)
    first = card(dual)
    assert first["order"]["lines"][0]["item_code"] == "A—201"
    history(dual, "A-201")
    # History changes invalidate confirmation, without modifying the shown card.
    assert observe(dual).status_code == 200
    rejected(confirm(dual), "CHAT_CONTEXT_CHANGED")
    refreshed = prepare(dual, reading=None).json()
    assert refreshed["order"]["lines"][0]["item_code"] == "A-201"
    assert first["order"]["lines"][0]["item_code"] == "A—201"


def test_dash_unrelated_history_is_not_disclosed_and_does_not_change_card(dual):
    history(dual, "A—201")
    history(dual, "SYN-UNRELATED-BEFORE", unit="KG")
    dash_readings(dual)
    first = card(dual)
    assert "SYN-UNRELATED" not in str(first)
    history(dual, "SYN-UNRELATED-AFTER", unit="KG")
    assert prepare(dual, reading=None).json() == first
    assert observe(dual).status_code == 200
    assert confirm(dual).status_code == 200


def test_removed_history_reverts_its_automatic_spelling_on_the_next_card(dual):
    prior = history(dual, "A—201")
    dash_readings(dual)
    first = card(dual)
    assert first["ready"] and first["order"]["lines"][0]["item_code"] == "A—201"
    assert observe(dual).status_code == 200
    removed = dual.pg.api.command(
        f"/api/v1/orders/{prior['order_id']}/delete",
        {"expected_version": 1, "reason": "Synthetic retired order"},
    )
    assert removed.status_code == 200, removed.text
    rejected(confirm(dual), "CHAT_CONTEXT_CHANGED")
    refreshed = card(dual, reading=None)
    assert refreshed["dual_read"]["historical_item_codes"] == {}
    assert refreshed["order"]["lines"][0]["item_code"] == "A-201"
    assert refreshed["order"]["lines"][0]["description"] == "A-201 Synthetic part"


def test_dash_old_dual_card_without_override_evidence_keeps_displayed_spelling(dual, monkeypatch):
    from factoryflow.modules.orders.adapters.chat_repository import ChatRepository

    history(dual, "A—201")
    dash_readings(dual)
    first = card(dual)
    history(dual, "A-201")
    latest = ChatRepository.latest

    def old_latest(self, *args):
        result = copy.deepcopy(latest(self, *args))
        if result and result.get("dual_read"):
            result.pop("item_code_overrides", None)
        return result

    monkeypatch.setattr(ChatRepository, "latest", old_latest)
    refreshed = prepare(dual, reading=None).json()
    assert refreshed["order"] == first["order"]
    assert "item_code_overrides" not in refreshed["dual_read"]


def test_agent_dash_history_unit_difference_is_nonblocking_and_not_duplicate(dual):
    historical = history(dual, "A—201", unit="KG")
    dash_readings(dual)
    first = card(dual)
    assert "UNIT_HISTORY_CONFLICT" not in {q["code"] for q in first["questions"]}
    assert first["ready"]
    assert first["order"]["lines"][0]["item_code"] == "A—201"
    # The current unit differs: this is not a duplicate quantity/unit signature.
    assert "POSSIBLE_DUPLICATE" not in {q["code"] for q in first["questions"]}
    assert historical["order_id"]


def test_dash_duplicate_signature_and_organization_boundary(dual):
    from factoryflow.kernel.contracts import Actor
    from factoryflow.modules.orders.adapters.chat_repository import ChatRepository

    history(dual, "A—201", quantity="12")
    dash_readings(dual)
    first = card(dual)
    assert "POSSIBLE_DUPLICATE" in {q["code"] for q in first["questions"]}
    foreign = Actor(uuid4(), uuid4(), "synthetic-foreign", "operator")
    with dual.pg.owner.begin() as conn:
        assert ChatRepository(conn).context(
            foreign,
            dual.pg.customer_id,
            "SYN-FOREIGN",
            first["order"]["lines"],
            compare_item_codes=True,
        ) == ({}, [], {})


def conflict(dual, field="quantity", wrong="99"):
    reading = copy.deepcopy(dual.reading)
    reading["lines"][0][field] = wrong
    response = prepare(dual, reading)
    assert response.status_code == 200, response.text
    dual.card = response.json()
    questions = dual.card["unresolved_questions"]
    assert [(q["code"], q["field"]) for q in questions] == [
        ("READING_CONFLICT", f"lines.0.{field}")
    ]
    assert not dual.card["ready"]
    return questions[0]


def answer(dual, question, reply, value, field="quantity", host=True):
    if host:
        assert observe(dual, reply=reply).status_code == 200
    lines = copy.deepcopy(dual.card["order"]["lines"])
    lines[0][field] = value
    return prepare(
        dual,
        reading=None,
        previous_id=dual.card["prepared_id"],
        changes={"lines": lines},
        answers=[
            {
                "code": question["code"],
                "field": question["field"],
                "answer": reply,
            }
        ],
    )


def assert_blocked_result(dual, response):
    if response.status_code == 200:
        dual.card = response.json()
        assert not dual.card["ready"] and dual.card["unresolved_questions"]
    else:
        assert response.status_code in (403, 409, 422), response.text
    assert count_orders(dual) == 0


def test_first_independent_reading_is_retained_and_exact_retry_reuses_card(dual):
    first = card(dual)
    assert first["ready"] and first["questions"] == []
    assert first["dual_read"]["agent_reading"] == dual.reading
    assert first["dual_read"]["local_reading"]["lines"][0]["quantity"] == "12"
    assert prepare(dual).json() == first
    # Omitting the reading on a retry must preserve the accepted raw pair.
    assert prepare(dual, reading=None).json() == first
    assert count_orders(dual) == 0


def test_policy_change_requires_a_new_card_and_can_be_reversed(dual, monkeypatch):
    reading = copy.deepcopy(dual.reading)
    reading["lines"][0].pop("unit")
    first = card(dual, reading=reading)
    assert first["ready"] and "（仅本机读到）" in first["text"]
    assert observe(dual).status_code == 200
    service = dual.pg.app.state.services.chat_orders
    monkeypatch.setattr(service, "require_single_source", True)
    rejected(confirm(dual), "CHAT_CONTEXT_CHANGED")
    strict = card(dual, reading=None)
    # Agent-first drafts never reintroduce blanket single-source questions.
    assert strict["ready"] and strict["unresolved_questions"] == []
    assert strict["prepared_id"] != first["prepared_id"]
    assert "（仅本机读到）" in strict["text"]
    monkeypatch.setattr(service, "require_single_source", False)
    assert card(dual, reading=None)["ready"]
    assert count_orders(dual) == 0


def test_agent_owns_rows_at_order_limit_without_appending_unmatched_ocr_row(dual):
    reading = copy.deepcopy(dual.reading)
    reading["lines"] = [
        {"item_code": f"SYN-{index}", "quantity": str(index + 100), "unit": "PCS"}
        for index in range(200)
    ]
    preview = card(dual, reading=reading)
    codes = {q["code"] for q in preview["unresolved_questions"]}
    assert codes == set()
    assert len(preview["order"]["lines"]) == 200
    assert preview["dual_read"]["local_reading"]["lines"] == dual.candidate["lines"]
    assert len(preview["dual_read"]["agent_reading"]["lines"]) == 200
    assert preview["ready"]
    assert observe(dual).status_code == 200
    assert confirm(dual).status_code == 200
    assert count_orders(dual) == 1


@pytest.mark.parametrize(
    "scope",
    [
        SCOPE,
        {**SCOPE, "conversation_id": "synthetic-other"},
        {"client": "doubao", "conversation_id": "synthetic-other"},
    ],
)
def test_old_card_prevents_late_independent_reading_across_source_scopes(dual, scope):
    first = prepare(dual, reading=None)
    assert first.status_code == 200, first.text
    response = prepare(dual, **scope)
    assert response.status_code in (409, 422), response.text
    assert prepare(dual, reading=None).json() == first.json()


@pytest.mark.parametrize(
    "scope",
    [
        SCOPE,
        {**SCOPE, "conversation_id": "synthetic-other"},
        {"client": "doubao", "conversation_id": "synthetic-other"},
    ],
)
def test_bound_raw_reading_cannot_be_replaced_on_retry_or_other_client(dual, scope):
    first = card(dual)
    tampered = copy.deepcopy(dual.reading)
    tampered["lines"][0]["quantity"] = "999"
    response = prepare(dual, tampered, **scope)
    assert response.status_code in (409, 422), response.text
    assert prepare(dual).json() == first


def test_absent_agent_reading_keeps_legacy_card_and_confirmation(dual):
    response = prepare(dual, reading=None)
    assert response.status_code == 200, response.text
    dual.card = response.json()
    assert dual.card["ready"] and dual.card["questions"] == []
    assert observe(dual).status_code == 200
    assert confirm(dual).status_code == 200
    assert count_orders(dual) == 1


def test_single_wrong_quantity_is_one_question_and_confirmation_cannot_clear_it(dual):
    conflict(dual)
    assert observe(dual).status_code == 200
    rejected(confirm(dual), "CHAT_QUESTIONS_UNRESOLVED")
    assert count_orders(dual) == 0


@pytest.mark.parametrize("reply", ["确认", "确认这张", "不知道，先别录", "数量确认无误"])
def test_vague_or_uncertain_reply_does_not_resolve_numeric_conflict(dual, reply):
    question = conflict(dual)
    assert_blocked_result(dual, answer(dual, question, reply, "12"))


@pytest.mark.parametrize("dual", ["235"], indirect=True)
@pytest.mark.parametrize(("client", "reply"), [("workbuddy", "采用 Agent"), ("doubao", "2.35")])
def test_chat_choice_updates_only_the_draft_then_confirm_once(dual, client, reply):
    reading = copy.deepcopy(dual.reading)
    reading["lines"][0]["source_unit_price"] = "2.35"
    first = card(dual, reading=reading, client=client)
    (question,) = first["unresolved_questions"]
    choice = {"field": question["field"], "code": question["code"], "answer": reply}
    response = prepare(
        dual, reading=None, client=client, previous_id=first["prepared_id"], answers=[choice]
    )
    assert response.status_code == 200, response.text
    dual.card = response.json()
    assert dual.card["prepared_id"] != first["prepared_id"]
    assert dual.card["ready"] and dual.card["unresolved_questions"] == []
    assert dual.card["order"]["lines"][0]["source_unit_price"] == "2.35"
    assert '源单价："2.35"' in dual.card["text"]
    assert "已核验的人工回答" not in dual.card["text"]
    assert dual.card["dual_read"] == first["dual_read"]
    rejected(confirm(dual, client=client), "CHAT_HUMAN_APPROVAL_REQUIRED")
    assert count_orders(dual) == 0
    assert observe(dual, client=client, reply="确认这张").status_code == 200
    receipt = confirm(dual, client=client)
    assert receipt.status_code == 200, receipt.text
    rejected(confirm(dual, client=client), "CHAT_ALREADY_CONFIRMED")
    assert count_orders(dual) == 1
    saved = dual.pg.runtime.orders.evidence(dual.pg.actor, UUID(receipt.json()["revision_id"]))
    review = saved["content"]["mobile_confirmation"]
    assert review["answers"] == [] and review["approval"]["reply"] == "确认这张"
    assert review["draft_choices"] == [choice] and review["dual_read"] == first["dual_read"]


def test_only_the_current_card_and_its_open_field_can_take_a_choice(dual):
    question = conflict(dual)
    choice = {"field": question["field"], "code": question["code"], "answer": "采用本机"}
    request = {"reading": None, "answers": [choice]}
    assert prepare(dual, **request).status_code == 422
    request["previous_id"] = dual.card["prepared_id"]
    rejected(
        prepare(dual, **request, conversation_id="another-task"), "CHAT_PREPARE_ORIGINAL_FIRST"
    )
    wrong_field = {**choice, "field": "lines.1.source_unit_price"}
    assert prepare(dual, **{**request, "answers": [wrong_field]}).status_code == 422
    fresh = prepare(dual, **request)
    assert fresh.status_code == 200, fresh.text
    rejected(prepare(dual, **request), "CHAT_SUPERSEDED")
    assert count_orders(dual) == 0


@pytest.mark.parametrize(
    ("field", "wrong", "reply", "value"),
    [
        ("quantity", "99", "数量是12", "99"),
        ("source_unit_price", "9.50", "单价是2.50", "9.50"),
    ],
)
def test_answer_must_determine_effective_value_not_just_clear_question(
    dual,
    field,
    wrong,
    reply,
    value,
):
    question = conflict(dual, field, wrong)
    assert_blocked_result(dual, answer(dual, question, reply, value, field))


@pytest.mark.parametrize(
    ("field", "wrong", "reply", "value"),
    [
        ("quantity", "99", "数量是12", "12"),
        ("quantity", "99", "数量是99", "99"),
        ("source_unit_price", "9.50", "单价是2.50", "2.50"),
        ("source_unit_price", "9.50", "单价是9.50", "9.50"),
    ],
)
def test_explicit_answer_selects_actual_value_and_keeps_both_raw_readings(
    dual,
    field,
    wrong,
    reply,
    value,
):
    question = conflict(dual, field, wrong)
    raw = copy.deepcopy(dual.card["dual_read"])
    response = answer(dual, question, reply, value, field)
    assert response.status_code == 200, response.text
    dual.card = response.json()
    assert dual.card["ready"] and dual.card["unresolved_questions"] == []
    assert dual.card["order"]["lines"][0][field] == value
    assert dual.card["dual_read"] == raw
    assert (
        observe(
            dual,
            shown_message_id="synthetic-corrected-card",
            reply_message_id="synthetic-corrected-human",
        ).status_code
        == 200
    )
    result = confirm(dual)
    assert result.status_code == 200, result.text
    rejected(confirm(dual), "CHAT_ALREADY_CONFIRMED")
    evidence = dual.pg.runtime.orders.evidence(
        dual.pg.actor,
        UUID(result.json()["revision_id"]),
    )["content"]
    assert evidence["mobile_confirmation"]["dual_read"] == raw
    stored_field = "source_quantity_text" if field == "quantity" else field
    assert evidence["order"]["lines"][0][stored_field] == value
    assert count_orders(dual) == 1


@pytest.mark.parametrize("client", ["workbuddy", "doubao"])
def test_existing_customer_matching_readings_confirm_once_and_store_raw_pair(dual, client):
    response = prepare(dual, client=client)
    assert response.status_code == 200, response.text
    dual.card = response.json()
    assert dual.card["ready"] and dual.card["questions"] == []
    assert observe(dual, client=client).status_code == 200
    result = confirm(dual, client=client)
    assert result.status_code == 200, result.text
    rejected(confirm(dual, client=client), "CHAT_ALREADY_CONFIRMED")
    receipt = result.json()
    assert receipt["customer_name"] == "Synthetic Customer"
    evidence = dual.pg.runtime.orders.evidence(dual.pg.actor, UUID(receipt["revision_id"]))[
        "content"
    ]
    assert evidence["mobile_confirmation"]["dual_read"] == dual.card["dual_read"]
    assert evidence["mobile_confirmation"]["dual_read"]["agent_reading"] == dual.reading
    assert count_orders(dual) == 1


def test_explicit_numeric_correction_recomputes_fresh_card_without_old_question(dual):
    question = conflict(dual)
    previous = answer(dual, question, "采用本机", "12")
    assert previous.status_code == 200 and previous.json()["ready"]
    dual.card = previous.json()
    lines = copy.deepcopy(dual.card["order"]["lines"])
    lines[0]["quantity"] = "99"
    changed = prepare(
        dual, reading=None, previous_id=dual.card["prepared_id"], changes={"lines": lines}
    )
    assert changed.status_code == 200, changed.text
    dual.card = changed.json()
    assert dual.card["ready"] and dual.card["unresolved_questions"] == []
    assert dual.card["order"]["lines"][0]["quantity"] == "99"
    assert dual.card["prepared_id"] != previous.json()["prepared_id"]
    assert '第 1 行数量："12" → "99"' in dual.card["text"]
    assert (
        observe(
            dual, shown_message_id="corrected-show", reply_message_id="corrected-confirm"
        ).status_code
        == 200
    )
    assert confirm(dual).status_code == 200
    assert count_orders(dual) == 1


def test_first_prepare_accepts_customer_and_correction_preserving_raw_readings(dual):
    dual.reading["lines"][0]["quantity"] = "13"
    lines = copy.deepcopy(dual.reading["lines"])
    lines[0]["quantity"] = "24"
    request = {"customer_id": str(dual.pg.customer_id), "changes": {"lines": lines}}
    first = card(dual, **request)
    assert first["ready"] and count_orders(dual) == 0
    assert first["order"]["lines"][0]["quantity"] == "24"
    assert first["dual_read"]["agent_reading"]["lines"][0]["quantity"] == "13"
    assert first["dual_read"]["local_reading"]["lines"][0]["quantity"] == "12"
    assert "这次改了什么：" in first["text"] and '→ "24"' in first["text"]
    assert prepare(dual, **request).json() == first
    assert prepare(dual, reading=None).json() == first
    rejected(confirm(dual), "CHAT_HUMAN_APPROVAL_REQUIRED")
    assert observe(dual).status_code == 200
    assert confirm(dual).status_code == 200 and count_orders(dual) == 1


def test_first_correction_keeps_other_numeric_conflict_on_replay(dual):
    dual.reading["lines"][0].update(quantity="13", source_unit_price="3.50")
    lines = copy.deepcopy(dual.reading["lines"])
    lines[0].update(quantity="24")
    first = card(dual, changes={"lines": lines})
    fields = {q["field"] for q in first["unresolved_questions"]}
    assert "lines.0.quantity" not in fields
    assert "lines.0.source_unit_price" in fields
    assert not first["ready"] and count_orders(dual) == 0
    retry = prepare(dual, reading=None).json()
    assert retry == first and not retry["ready"]
    assert observe(dual).status_code == 200
    rejected(confirm(dual), "CHAT_QUESTIONS_UNRESOLVED")


def test_first_card_applies_only_the_requested_row_fields(dual):
    raw = "PET绝缘麦拉片"
    renamed = raw + "（核样）"
    lines = [
        dict(dual.reading["lines"][0], item_name=name)
        for name in ("合成件一", "合成件二", "合成件三", raw)
    ]
    dual.reading["lines"] = lines
    edits = [{"line_number": 4, "item_name": renamed}]
    first = card(dual, customer_id=str(dual.pg.customer_id), row_edits=edits)
    assert [line["item_name"] for line in first["order"]["lines"]] == [
        "合成件一",
        "合成件二",
        "合成件三",
        renamed,
    ]
    assert first["dual_read"]["agent_reading"]["lines"] == lines
    assert f'第 4 行名称："{raw}" → "{renamed}"' in first["text"]
    assert prepare(dual, row_edits=edits).json()["prepared_id"] == first["prepared_id"]
    assert count_orders(dual) == 0
    for invalid in ([{"line_number": 5, "item_name": renamed}], edits * 2, [{"line_number": 1}]):
        assert prepare(dual, previous_id=first["prepared_id"], row_edits=invalid).status_code >= 400
    assert prepare(dual, changes={"lines": lines}, row_edits=edits).status_code >= 400
