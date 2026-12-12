"""Bounded local re-read of a missing total label; never create numeric evidence."""

import math
import re
import time
from bisect import bisect_right

from factoryflow.modules.documents.domain.table_candidate import _header_at, _rows


def recover_total_label(image, layout_lines, root, page_index, python, deadline, budget, recognize):
    rows = _rows({"layout_lines": layout_lines})
    columns = None
    candidates = []
    for index, row in enumerate(rows):
        header, _ = _header_at(rows, index)
        if header and header[0]:
            columns = header[0]
            continue
        if columns is None or len(row) != 2:
            continue
        if not all(re.fullmatch(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?", w["text"]) for w in row):
            continue
        centers = [c for _, c in columns]
        edges = [(a + b) / 2 for a, b in zip(centers, centers[1:], strict=False)]
        kinds = [columns[bisect_right(edges, w["x"] + w["width"] / 2)][0] for w in row]
        if kinds != ["quantity", "source_amount"]:
            continue
        candidates.append((row, edges[0]))
    if len(candidates) != 1 or budget["remaining"] <= 0 or time.monotonic() >= deadline:
        return layout_lines, []
    row, label_right = candidates[0]
    height = max(w["height"] for w in row)
    # Crop only the blank label side at the observed numeric band's height.
    # No number from this re-read is accepted into layout or printed totals.
    box = (
        0,
        max(0, math.floor(min(w["y"] for w in row) - height)),
        min(math.ceil(label_right), math.floor(min(w["x"] for w in row) - height)),
        min(image.height, math.ceil(max(w["y"] + w["height"] for w in row) + height)),
    )
    if not (0 < box[2] <= 2048 and 0 < box[3] - box[1] <= 256):
        return layout_lines, []
    budget["remaining"] -= 1
    from PIL import Image, ImageOps

    crop = ImageOps.expand(image.crop(box), border=16, fill="white")
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
    try:
        raw = recognize(crop, root, f"{page_index}-total-label", python, deadline)
    except Exception:
        raw = {"error_code": "OCR_UNAVAILABLE", "lines": []}
    accepted = []
    if not raw.get("error_code"):
        words = [w for line in raw.get("lines", []) for w in line.get("words", [])]
        if len(words) == 1:
            word = words[0]
            values = [word.get(k) for k in ("x", "y", "width", "height")]
            if re.fullmatch(r"(?:合[计計]|[总總][计計])[:：]?", word.get("text", "")) and all(
                type(v) in (int, float) and math.isfinite(v) for v in values
            ):
                x, y, width, h = values
                if 0 <= x < x + width <= crop.width and 0 <= y < y + h <= crop.height:
                    observed = dict(
                        text=word["text"],
                        x=x / 2 - 16,
                        y=y / 2 - 16 + box[1],
                        width=width / 2,
                        height=h / 2,
                    )
                    center = observed["y"] + observed["height"] / 2
                    if (
                        0 <= observed["x"] < observed["x"] + observed["width"] <= box[2]
                        and box[1] <= observed["y"]
                        and observed["y"] + observed["height"] <= box[3]
                        and abs(center - (row[0]["y"] + row[0]["height"] / 2)) <= height
                    ):
                        accepted.append(observed)
    records = [
        {"raw": raw, "crop_box": list(box), "padding": 16, "scale": 2, "accepted_words": accepted}
    ]
    return ([*layout_lines, {"words": accepted}] if accepted else layout_lines), records
