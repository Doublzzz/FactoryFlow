"""Model statements must be grounded before they can become UI suggestions."""

import json
from dataclasses import replace

import pytest
from factoryflow.kernel.contracts import BusinessError
from test_statement_checks import CheckStore, uid


def finding(**changes):
    return {
        "source_ref": f"{uid(20)}/{uid(31)}",
        "kind": "quantity_difference",
        "quote": "SYN-A 这批实收 8 PCS，差 2 PCS 先核实",
        "reported_quantity": "8",
        "reported_unit": "PCS",
        "quantity_scope": "this_delivery",
        "reason": "客户本批实收数量与送货数量不同",
        "question": "请核实差额的原因。",
    } | changes


def reply(findings=None, content=None):
    return {
        "content": content
        if content is not None
        else json.dumps(
            {"findings": [finding()] if findings is None else findings}, ensure_ascii=False
        ),
        "requested_model": "synthetic-test-model",
        "response_model": "synthetic-test-model-v1",
        "request_id": "synthetic-response",
        "elapsed_ms": 10,
        "usage": {"prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50},
    }


def analyze(store, response=None, mutate=None, records=None):
    context = store.context()

    def provider(actual):
        assert store.active is False, "Do not hold a DB transaction across a model request"
        assert actual["context_digest"] == context["context_digest"]
        if mutate:
            mutate()
        return response or reply()

    service = store.service(
        provider=provider, evidence=records.append if records is not None else None
    )
    return service.analyze(store.actor, uid(4), uid(5), context["context_digest"])


def test_exact_supported_quantity_uses_decimal_difference_and_preserves_evidence():
    store, records = CheckStore(), []
    result = analyze(store, records=records)
    assert result["status"] == "ready"
    row = result["findings"][0]
    assert row["comparison_quantity"] == "10" and row["difference"] == "2"
    assert row["can_review"] and row["validation"] == "supported"
    assert len(result["uncovered_source_refs"]) == 2
    assert records[0]["context"]["feedback"]["note"] == store.feedback["note"]
    assert records[0]["raw_content"] == reply()["content"]
    assert store.statement["version"] == 1 and store.statement["lines"][0]["quantity"] == "10"


@pytest.mark.parametrize("ending", ["；", "; ", "。", "\n", "！", "；\n"])
def test_quote_with_sentence_ending_does_not_include_the_following_source(ending):
    store = CheckStore()
    quote = finding()["quote"] + ending
    store.feedback["note"] = quote + "SYN-B 这 20 PCS、单价 1 CNY 确认，下月结。"
    row = analyze(store, reply([finding(quote=quote)]))["findings"][0]
    assert row["quote"] == quote
    assert row["validation"] == "supported" and row["difference"] == "2"
    assert row["can_review"]


def test_next_period_quote_with_sentence_ending_excludes_the_following_conflict():
    store = CheckStore()
    quote = "SYN-B 这 20 PCS、单价 1 CNY 确认，下月结；"
    store.feedback["note"] = quote + "SYN-C 你们记 5 PCS，我们记 5 KG，单位还要问仓库。"
    row = analyze(
        store,
        reply(
            [
                finding(
                    source_ref=f"{uid(20)}/{uid(32)}",
                    kind="next_period",
                    quote=quote,
                    reported_quantity="20",
                )
            ]
        ),
    )["findings"][0]
    assert row["kind"] == "next_period" and row["validation"] == "supported"
    assert row["difference"] is None and not row["can_review"]


@pytest.mark.parametrize(
    "ending,include_ending",
    [
        ("?", True),
        ("？", True),
        ("？", False),
        ("!?", True),
        ("!?", False),
        ("！？", True),
        ("！？", False),
    ],
)
def test_question_ending_is_not_a_confirmed_receipt(ending, include_ending):
    store = CheckStore()
    claim = "SYN-A 这批实收 8 PCS"
    store.feedback["note"] = claim + ending + "SYN-B 这 20 PCS 确认。"
    quote = claim + ending if include_ending else claim
    row = analyze(store, reply([finding(quote=quote)]))["findings"][0]
    assert row["kind"] == "needs_confirmation"
    assert row["difference"] is None and not row["can_review"]


def test_model_does_not_run_on_empty_stale_or_unauthorized_input():
    store = CheckStore()
    calls = []
    service = store.service(provider=lambda context: calls.append(context))
    with pytest.raises(BusinessError, match="WRITE_FORBIDDEN"):
        service.analyze(replace(store.actor, role="viewer"), uid(4), uid(5), "0" * 64)
    with pytest.raises(BusinessError, match="STATEMENT_CHECK_STALE"):
        service.analyze(store.actor, uid(4), uid(5), "0" * 64)
    store.feedback["note"] = "  "
    current = store.context()
    with pytest.raises(BusinessError, match="STATEMENT_CHECK_TEXT_REQUIRED"):
        service.analyze(store.actor, uid(4), uid(5), current["context_digest"])
    assert calls == []


def test_absent_provider_is_optional_and_returns_safe_error():
    store = CheckStore()
    current = store.context()
    with pytest.raises(BusinessError, match="STATEMENT_AI_NOT_CONFIGURED"):
        store.service().analyze(store.actor, uid(4), uid(5), current["context_digest"])


def test_late_result_cannot_offer_review_after_context_changes():
    store = CheckStore()
    result = analyze(store, mutate=lambda: store.statement.update(version=2))
    assert result["status"] == "stale"
    assert not any(row["can_review"] for row in result["findings"])


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "{",
        '{"findings":[],"findings":[]}',
        '{"findings":[],"total":123}',
        '{"findings":NaN}',
    ],
)
def test_invalid_model_json_never_becomes_a_successful_empty_check(value):
    with pytest.raises(BusinessError, match="STATEMENT_AI_INVALID_RESPONSE"):
        analyze(CheckStore(), reply(content=value))


@pytest.mark.parametrize(
    "changes",
    [
        {"source_ref": "fabricated/source"},
        {"quote": "客户没说过这句话"},
        {"reported_quantity": 8.0},
        {"kind": "confirm_everything"},
        {"reported_quantity": "8", "confidence": 0.99},
    ],
)
def test_wrong_reference_quote_numeric_type_and_extra_fields_are_rejected(changes):
    with pytest.raises(BusinessError, match="STATEMENT_AI_INVALID_RESPONSE"):
        analyze(CheckStore(), reply([finding(**changes)]))


@pytest.mark.parametrize(
    "note,quote,scope",
    [
        ("SYN-A 累计实收 8 PCS", "SYN-A 累计实收 8 PCS", "cumulative"),
        ("SYN-A 这批不是实收 8 PCS，需要核实", "实收 8 PCS", "this_delivery"),
        ("SYN-A 这批可能实收 8 PCS", "SYN-A 这批可能实收 8 PCS", "this_delivery"),
        ("SYN-A 和 SYN-B 这批实收 8 PCS", "这批实收 8 PCS", "this_delivery"),
        ("SYN-A 这批实收 18 PCS，差 8 PCS", "SYN-A 这批实收 18 PCS，差 8 PCS", "this_delivery"),
    ],
)
def test_ambiguous_or_misattributed_number_is_only_a_question(note, quote, scope):
    store = CheckStore()
    store.feedback["note"] = note
    result = analyze(store, reply([finding(quote=quote, quantity_scope=scope)]))
    row = result["findings"][0]
    assert row["validation"] == "needs_confirmation"
    assert row["difference"] is None and not row["can_review"]


def test_existing_unit_alias_is_allowed_but_cross_unit_conversion_is_not():
    store = CheckStore()
    store.feedback["note"] = "SYN-A 这批实收 8 件"
    result = analyze(store, reply([finding(quote=store.feedback["note"], reported_unit="件")]))
    assert result["findings"][0]["difference"] == "2"
    store.feedback["note"] = "SYN-A 这批实收 8 KG"
    result = analyze(store, reply([finding(quote=store.feedback["note"], reported_unit="KG")]))
    assert result["findings"][0]["difference"] is None
    assert not result["findings"][0]["can_review"]


def test_duplicate_item_name_or_conflicting_model_claims_disable_shortcut():
    store = CheckStore()
    store.statement["lines"][0]["source"]["item_name"] = "合成同名货物"
    store.statement["lines"][1]["source"]["item_name"] = "合成同名货物"
    store.feedback["note"] = "合成同名货物这批实收 8 PCS"
    result = analyze(store, reply([finding(quote=store.feedback["note"])]))
    assert result["findings"][0]["difference"] is None
    store = CheckStore()
    result = analyze(store, reply([finding(), finding(reported_quantity="2")]))
    assert not any(row["can_review"] for row in result["findings"])


def test_old_feedback_and_prior_processing_do_not_offer_another_review():
    store = CheckStore()
    store.statement["version"] = 2
    result = analyze(store)
    assert result["status"] == "ready"
    assert not result["findings"][0]["can_review"]


def test_unrecognized_future_period_claim_is_not_promoted_to_customer_approval():
    store = CheckStore()
    store.feedback["note"] = "SYN-A 数量没有确认，下月再核对"
    proposed = finding(
        kind="next_period",
        quote=store.feedback["note"],
        reported_quantity=None,
        reported_unit=None,
        quantity_scope="unknown",
    )
    row = analyze(store, reply([proposed]))["findings"][0]
    assert row["kind"] == "needs_confirmation" and not row["can_review"]


@pytest.mark.parametrize(
    "note,quote",
    [
        ("SYN-A 先查单，合成零件乙这批实收 8 PCS", "SYN-A 先查单，合成零件乙这批实收 8 PCS"),
        ("SYN-A 这批实收 8 PCS；SYN-A 这批实收 9 PCS", "SYN-A 这批实收 8 PCS"),
        ("SYN-A 这批实收 8 PCS", "这批实收 8 PCS"),
        ("SYN-A 这批实收 8 PCS，后来这批实收 9 PCS", "SYN-A 这批实收 8 PCS"),
        ("SYN-A 这批实收 8 PCS", "SYN-A"),
        ("SYN-A 这批实收 8 PCS。更正：这批实收 9 PCS。", "SYN-A 这批实收 8 PCS"),
        ("SYN-A 这批实收 8 PCS 或 9 PCS", "SYN-A 这批实收 8 PCS"),
        ("SYN-A 先查单，B-ONLY-NO 这批实收 8 PCS", "SYN-A 先查单，B-ONLY-NO 这批实收 8 PCS"),
    ],
)
def test_source_and_quantity_must_be_unambiguous_in_full_reply(note, quote):
    store = CheckStore()
    store.statement["lines"][1]["source"]["item_name"] = "合成零件乙"
    store.statement["lines"][1]["external_document_number"] = "B-ONLY-NO"
    store.feedback["note"] = note
    row = analyze(store, reply([finding(quote=quote)]))["findings"][0]
    assert row["difference"] is None and not row["can_review"]


@pytest.mark.parametrize(
    "suffix",
    ["数量确认中，下月再核对", "数量确认，下月再核对", "数量待确认，下月结", "不确认，下月结"],
)
def test_future_recheck_is_not_a_settlement_instruction(suffix):
    store = CheckStore()
    store.feedback["note"] = "SYN-A " + suffix
    row = analyze(
        store,
        reply(
            [
                finding(
                    kind="next_period",
                    quote=store.feedback["note"],
                    reported_quantity=None,
                    reported_unit=None,
                )
            ]
        ),
    )["findings"][0]
    assert row["kind"] == "needs_confirmation"


def test_explicit_recognition_and_next_month_settlement_remain_supported():
    store = CheckStore()
    quote = "SYN-B 这 20 PCS、单价 1 CNY 确认，下月结"
    row = analyze(
        store,
        reply(
            [
                finding(
                    source_ref=f"{uid(20)}/{uid(32)}",
                    kind="next_period",
                    quote=quote,
                    reported_quantity=None,
                    reported_unit=None,
                )
            ]
        ),
    )["findings"][0]
    assert row["kind"] == "next_period" and row["validation"] == "supported"
