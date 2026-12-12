"""Read-only, version-bound quantity and delivery-date proposals."""

import json
from datetime import date
from decimal import Decimal
from urllib.parse import quote
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LineChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: UUID
    quantity: str | None = Field(default=None, max_length=64, pattern=r"^[0-9]+(?:\.[0-9]{1,3})?$")
    due_date: str | None = None


def proposed_quantity(line, requested):
    if requested is None:
        return line["quantity"]
    number = Decimal(requested)
    if (
        number > Decimal("9223372036854775.807")
        or number < Decimal(line["delivered_quantity"]) + Decimal(line["short_closed_quantity"])
        or (
            line["quantity_policy"]["mode"] == "INTEGER_ONLY"
            and number != number.to_integral_value()
        )
    ):
        raise ValueError("INVALID_ARGUMENT")
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def propose_changes(order, changes, origin):
    if order["status"] != "active" or not 1 <= len(changes) <= 200:
        raise ValueError("INVALID_ARGUMENT")
    remaining = {str(row["id"]): row for row in order["lines"]}
    lines, summary = [], []
    for change in changes:
        line_id = str(change.line_id)
        row = remaining.pop(line_id, None)
        if row is None:
            raise ValueError("INVALID_ARGUMENT")
        before = row.get("due_date")
        due = change.due_date if "due_date" in change.model_fields_set else before
        if due is not None and date.fromisoformat(due).isoformat() != due:
            raise ValueError("INVALID_ARGUMENT")
        quantity = proposed_quantity(row, change.quantity)
        if before == due and Decimal(row["quantity"]) == Decimal(quantity):
            raise ValueError("INVALID_ARGUMENT")
        item = {
            "line_id": line_id,
            "before_due_date": before,
            "due_date": due,
            "before_quantity": row["quantity"],
            "quantity": quantity,
        }
        lines.append(item)
        summary.append(
            {
                "line_number": row["line_number"],
                "description": row["description"],
                "unit": row["source_unit"],
                **item,
            }
        )
    proposal = {
        "order_id": str(order["id"]),
        "expected_version": order["version"],
        "lines": lines,
    }
    # The fragment carries no names, messages, credentials or approval flag.
    link = (
        origin + "/#order-amendment=" + quote(json.dumps(proposal, separators=(",", ":")), safe="")
    )
    return {
        "status": "proposal_only",
        **proposal,
        "customer_name": order["customer_name"],
        "order_number": order["order_number"],
        "review_lines": summary,
        "review_url": link,
        "next_step": (
            "打开 review_url 核对每行订购总量、单位和交期，补充客户原话及来源，再由人确认。"
        ),
    }
