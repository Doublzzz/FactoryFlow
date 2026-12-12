"""Synthetic local re-read eligibility and evidence bounds; no real OCR dependency."""

import time
from copy import deepcopy

import pytest
from factoryflow.modules.documents.adapters.total_label_ocr import recover_total_label
from factoryflow.modules.documents.domain.candidate import propose
from PIL import Image
from test_ordinal_document_candidate import page


def sample():
    return page(
        ["序号", "料号", "品名", "数量", "单价", "金额"],
        [
            (70, ["1", "G-6", "合成片", "17", "3", "51"]),
            (130, ["", "", "", "29", "", "94.73"]),
        ],
    )


def recover(p, word, budget=None):
    calls = []

    def reader(*args):
        calls.append(args)
        return {"lines": [{"words": [word]}]}

    lines, records = recover_total_label(
        Image.new("RGB", (1100, 250), "white"),
        p["lines"],
        None,
        1,
        None,
        time.monotonic() + 5,
        budget if budget is not None else {"remaining": 1},
        reader,
    )
    return lines, records, calls


def test_recovery_accepts_only_label_and_keeps_independent_original_numbers():
    p = sample()
    original = deepcopy(p)
    word = dict(text="合计", x=52, y=64, width=100, height=32)
    lines, records, calls = recover(p, word)
    assert len(calls) == 1
    assert records[0]["accepted_words"][0]["text"] == "合计"
    c = propose(p["rows"], pages=[dict(p, layout_lines=lines)])
    assert c["printed_total_quantity"] == "29"
    assert c["printed_total_amount"] == "94.73"
    assert len(c["lines"]) == 1
    assert c["lines"][0]["quantity"] == "17"
    assert p == original


@pytest.mark.parametrize(
    "word",
    [
        dict(text="94.73", x=52, y=64, width=100, height=32),
        dict(text="付款合计", x=52, y=64, width=100, height=32),
        dict(text="合计", x=-1, y=64, width=100, height=32),
        dict(text="合计", x=52, y=float("nan"), width=100, height=32),
        dict(text="合计", x=0, y=64, width=100, height=32),  # padded area outside source
        dict(text="合计", x=52, y=0, width=100, height=32),
    ],
)
def test_recovery_rejects_numeric_payment_or_invalid_crop_evidence(word):
    p = sample()
    lines, records, calls = recover(p, word)
    assert calls
    assert not records[0]["accepted_words"]
    assert lines == p["lines"]


def test_no_budget_or_nonunique_eligibility_never_runs_extra_ocr():
    p = sample()
    assert not recover(p, {}, {"remaining": 0})[2]
    p["lines"][0]["words"] += [
        dict(w, y=w["y"] + 60) for w in p["lines"][0]["words"] if w["y"] == 130
    ]
    assert not recover(p, {})[2]
