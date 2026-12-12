import json

import pytest
from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.orders.application.chat_reading_answers import apply_reading_answers
from factoryflow.platform.config import Settings


@pytest.mark.parametrize("reply", ["用 2.35", "单价改成2.35", "2.350", "采用　Agent"])
def test_clear_price_reply_uses_the_value_on_the_new_preview(reply):
    path = "lines.0.source_unit_price"
    order = {"lines": [{}]}
    pair = {path: {"local": "235", "agent": "2.35"}}
    answer = {"code": "READING_CONFLICT", "field": path, "answer": reply}
    apply_reading_answers({"conflicts": pair}, order, {}, [answer])
    assert order["lines"][0]["source_unit_price"] == "2.35"


@pytest.mark.parametrize("reply", ["235 还是 2.35", "最终值：不确定", "别用2.35", "数量改成2.35"])
def test_ambiguous_price_reply_cannot_remove_the_question(reply):
    path = "lines.0.source_unit_price"
    pair = {path: {"local": "235", "agent": "2.35"}}
    answer = {"code": "READING_CONFLICT", "field": path, "answer": reply}
    with pytest.raises(BusinessError, match="CHAT_READING_ANSWER_MISMATCH"):
        apply_reading_answers({"conflicts": pair}, {"lines": [{}]}, {}, [answer])


def test_single_source_policy_defaults_to_review_note_and_requires_a_boolean(tmp_path):
    config = tmp_path / "synthetic.json"
    base = {"database_url": "synthetic", "object_root": str(tmp_path)}
    for values, expected in [
        ({}, False),
        ({"chat_require_single_source_confirmation": True}, True),
    ]:
        config.write_text(json.dumps({**base, **values}), encoding="utf-8")
        assert Settings.load(config).chat_require_single_source_confirmation is expected
    for invalid in ["false", 0, None]:
        config.write_text(json.dumps({**base, "chat_require_single_source_confirmation": invalid}))
        with pytest.raises(ValueError, match="CHAT_SINGLE_SOURCE_CONFIGURATION_INVALID"):
            Settings.load(config)


def test_incompatible_choices_for_description_and_structured_code_cannot_drop_the_code():
    comparison = {
        "conflicts": {
            "lines.0.item_code": {"local": "A", "agent": "B"},
            "lines.0.description": {"local": "A X", "agent": "B X"},
        }
    }
    order = {"lines": [{"item_code": "A", "item_name": "X", "description": "A X"}]}
    answers = [
        {"code": "READING_CONFLICT", "field": "lines.0.item_code", "answer": "采用 Agent"},
        {"code": "READING_CONFLICT", "field": "lines.0.description", "answer": "采用本机"},
    ]
    with pytest.raises(BusinessError, match="CHAT_READING_ANSWER_MISMATCH"):
        apply_reading_answers(comparison, order, {}, answers)
