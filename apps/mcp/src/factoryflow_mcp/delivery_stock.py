"""Read-only exact-date stock comparison over the existing owning HTTP APIs."""

from datetime import date
from decimal import Decimal, InvalidOperation

from factoryflow_mcp.api import ReadError


def delivery_stock(api, due_on):
    if not isinstance(due_on, str) or date.fromisoformat(due_on).isoformat() != due_on:
        raise ValueError("INVALID_ARGUMENT")
    groups, unlinked, seen, cursor = {}, [], set(), None
    for _ in range(20):
        page = api.open_orders(cursor=cursor, limit=100, due_on=due_on, sort="due_date")
        for row in page["items"]:
            if row["id"] in seen or row.get("due_date") != due_on:
                raise ReadError("ORDER_QUERY_CHANGED")
            seen.add(row["id"])
            source = {
                key: row[key]
                for key in (
                    "id",
                    "order_id",
                    "order_number",
                    "customer_id",
                    "customer_name",
                    "source_unit",
                    "description",
                    "version",
                    "line_number",
                    "remaining_quantity",
                    "canonical_unit",
                    "due_date",
                )
            }
            material = row.get("material_id")
            if not material:
                unlinked.append(
                    {
                        **source,
                        "status": "unlinked",
                        "stock": None,
                        "shortage": None,
                    }
                )
                continue
            key = (material, row["canonical_unit"])
            group = groups.setdefault(
                key,
                {
                    "material_id": material,
                    "material": row.get("material"),
                    "canonical_unit": row["canonical_unit"],
                    "required_quantity": Decimal(0),
                    "lines": [],
                },
            )
            try:
                quantity = Decimal(row["remaining_quantity"])
                if not quantity.is_finite() or quantity < 0:
                    raise ValueError
            except (ValueError, InvalidOperation):
                raise ReadError("INVALID_UPSTREAM_RESPONSE") from None
            group["required_quantity"] += quantity
            group["lines"].append(source)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    else:
        raise ReadError("ORDER_QUERY_LIMIT")
    if len(groups) > 200:
        raise ReadError("ORDER_QUERY_LIMIT")
    items, accounts = [], {}
    for group in groups.values():
        material = group["material_id"]
        if material not in accounts:
            result = api.inventory(material_id=material)
            if len(result["items"]) != 1:
                raise ReadError("INVALID_UPSTREAM_RESPONSE")
            accounts[material] = result["items"][0]["account"]
        account = accounts[material]
        status, shortage = "unknown", None
        if account is not None:
            if (
                not isinstance(account, dict)
                or account.get("material_id") != material
                or not isinstance(account.get("balance"), str)
                or not isinstance(account.get("canonical_unit"), str)
                or any(
                    type(account.get(flag)) is not bool
                    for flag in ("needs_review", "has_skipped", "negative_balance")
                )
            ):
                raise ReadError("INVALID_UPSTREAM_RESPONSE")
            if not group["canonical_unit"] or group["canonical_unit"] != account["canonical_unit"]:
                status = "unit_mismatch"
            elif account["needs_review"] or account["has_skipped"] or account["negative_balance"]:
                status = "needs_review"
            else:
                try:
                    balance = Decimal(account["balance"])
                    if not balance.is_finite():
                        raise ValueError
                except (ValueError, InvalidOperation):
                    raise ReadError("INVALID_UPSTREAM_RESPONSE") from None
                if balance < 0:
                    status = "needs_review"
                else:
                    shortage = max(Decimal(0), group["required_quantity"] - balance)
                    status = "shortage" if shortage else "sufficient"
        items.append(
            {
                **group,
                "required_quantity": format(group["required_quantity"], "f"),
                "account": account,
                "shortage": format(shortage, "f") if shortage is not None else None,
                "status": status,
            }
        )
    return {
        "due_on": due_on,
        "items": items,
        "unlinked": unlinked,
        "complete": True,
        "notes": [
            "按同一物料和规范单位汇总该日期的未交量；未关联、未开账或待核实库存保留未知。",
            "订单和库存是顺序读取的账面快照，不是库存预留或发货授权；操作前须刷新核对版本。",
        ],
    }
