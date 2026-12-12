"""Read a single shipment's trace. Return evidence pointers only, never raw attachment data."""

import json
import re
from typing import Literal
from uuid import UUID

from pydantic import Field

from factoryflow_mcp.api import ReadError
from factoryflow_mcp.order_projection import Projection
from factoryflow_mcp.statement_projection import PositiveOrZero


class Source(Projection):
    customer_id: UUID
    delivery_id: UUID
    order_line_id: UUID
    order_number: str | None = None
    line_number: int = Field(ge=1)
    description: str
    quantity: PositiveOrZero
    source_unit: str | None
    currency: Literal["CNY", "USD"]


class Totals(Projection):
    approved_quantity: PositiveOrZero
    settled_quantity: PositiveOrZero
    pending_quantity: PositiveOrZero
    reserved_quantity: PositiveOrZero
    available_quantity: PositiveOrZero
    returned_quantity: PositiveOrZero
    review_quantity: PositiveOrZero


class Allocation(Projection):
    id: UUID
    approval_id: UUID
    statement_id: UUID
    customer_id: UUID
    status: str
    quantity: PositiveOrZero


class Period(Projection):
    id: UUID
    customer_id: UUID
    period_start: str
    period_end: str
    currency: Literal["CNY", "USD"]


def checked_source(row, customer):
    data = Source.model_validate_json(json.dumps(row["source"])).model_dump(mode="json")
    if data["customer_id"] != customer or any(
        data[k] != row[k] for k in ("delivery_id", "order_line_id")
    ):
        raise ValueError
    return {**data, "reference": f"FF:{data['delivery_id']}:{data['order_line_id']}"}


def linked_records(data, match):
    customer = match["customer_id"]
    periods = {}
    for raw in data["statements"]:
        period = Period.model_validate_json(json.dumps(raw)).model_dump(mode="json")
        if period["customer_id"] != customer or period["currency"] != match["currency"]:
            raise ValueError
        periods[period["id"]] = period

    lifecycle = data["lifecycle"]
    evidence = {row["id"]: row for row in lifecycle["evidence"] if row["kind"] == "feedback"}
    approvals = set()
    feedback = {}
    for row in lifecycle["approvals"]:
        if any(row[key] != match[key] for key in ("customer_id", "delivery_id", "order_line_id")):
            raise ValueError
        approvals.add(str(UUID(row["id"])))
        for identifier in (row["feedback_id"], (row.get("correction") or {}).get("evidence_id")):
            if identifier is None:
                continue
            reply = evidence[identifier]
            if reply["customer_id"] != customer or reply["statement_id"] not in periods:
                raise ValueError
            feedback[identifier] = {
                "statement_id": reply["statement_id"],
                "feedback_id": str(UUID(identifier)),
            }
    allocations = []
    for raw in lifecycle["allocations"]:
        item = Allocation.model_validate_json(json.dumps(raw)).model_dump(mode="json")
        if item["customer_id"] != customer or item["approval_id"] not in approvals:
            raise ValueError
        period = periods[item["statement_id"]]
        amount = data["allocation_amounts"].get(item["id"])
        if amount is not None and (
            not isinstance(amount, str) or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", amount)
        ):
            raise ValueError
        allocations.append(
            {
                **item,
                "amount": amount,
                "currency": period["currency"],
                "period_start": period["period_start"],
                "period_end": period["period_end"],
            }
        )
    return {
        "summary": Totals.model_validate_json(json.dumps(data)).model_dump(mode="json"),
        "periods": list(periods.values()),
        "feedback": list(feedback.values()),
        "allocations": allocations,
    }


def trace_statement(api, customer_id, query=None, file_sha256=None):
    customer = str(UUID(str(customer_id)))
    if (query is None) == (file_sha256 is None):
        raise ValueError
    params = {"customer_id": customer}
    if file_sha256 is not None:
        if not re.fullmatch(r"[a-f0-9]{64}", file_sha256):
            raise ValueError
        params["file_sha256"] = file_sha256
    else:
        if not query.strip() or len(query) > 300:
            raise ValueError
        params["query"] = query.strip()
    path = "/api/v1/statement-trace"
    values = api._get(path, params=params)
    try:
        if not isinstance(values["items"], list) or len(values["items"]) > 400:
            raise ValueError
        items = [checked_source(row, customer) for row in values["items"]]
        result = {"dataset": api.credentials.dataset, "source": path, "items": items}
        if len(items) != 1:
            return {**result, "status": "choose_source" if items else "no_match"}
        selected = items[0]
        data = api._get(
            path + "/source",
            params={key: selected[key] for key in ("customer_id", "delivery_id", "order_line_id")},
        )
        current = checked_source(data, customer)
        if (
            current["reference"] != selected["reference"]
            or current["currency"] != selected["currency"]
        ):
            raise ValueError
        return {
            **result,
            "status": "matched",
            **linked_records(data, current),
            "notes": [
                "Select a linked feedback ID with factoryflow_statement_check_context.",
                "Keep units and currency. No payment inference. Attachments were not read.",
            ],
        }
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ReadError("INVALID_UPSTREAM_RESPONSE") from None
