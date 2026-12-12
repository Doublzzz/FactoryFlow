"""Owned order persistence; open-lines has a read-only customer-name projection."""

import base64
import hashlib
import json
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text


def decimal_text(value):
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


class OrderRepository:
    def settlement_sources(self, actor, identifiers):
        if not identifiers:
            return []
        rows = self.conn.execute(
            text(
                "SELECT l.*,o.customer_id,o.currency FROM order_lines l JOIN orders o "
                "ON o.organization_id=l.organization_id AND o.id=l.order_id "
                "WHERE l.organization_id=:org AND l.id=ANY(:ids)"
            ),
            {"org": actor.organization_id, "ids": [UUID(str(value)) for value in identifiers]},
        ).mappings()
        return [
            {
                **self.line_view(row),
                "order_id": str(row["order_id"]),
                "revision_id": str(row["revision_id"]),
                "customer_id": str(row["customer_id"]),
                "currency": row["currency"],
            }
            for row in rows
        ]

    def __init__(self, conn):
        self.conn = conn

    def apply_delivery(self, actor, order_id, quantities, reverse):
        for identifier, quantity in quantities.items():
            self.conn.execute(
                text(
                    "UPDATE order_lines SET delivered_quantity=delivered_quantity+:delta "
                    "WHERE organization_id=:org AND order_id=:order AND id=:id"
                ),
                {
                    "delta": Decimal(quantity) * (-1 if reverse else 1),
                    "org": actor.organization_id,
                    "order": order_id,
                    "id": identifier,
                },
            )
        self.conn.execute(
            text("UPDATE orders SET version=version+1 WHERE organization_id=:org AND id=:id"),
            {"org": actor.organization_id, "id": order_id},
        )

    def insert_lines(self, actor, order_id, revision, order):
        for index, line in enumerate(order.lines, 1):
            structured = any(
                value is not None for value in (line.item_code, line.item_name, line.specification)
            )
            columns = ",item_code,item_name,specification" if structured else ""
            values = ",:item_code,:item_name,:specification" if structured else ""
            if line.due_date is not None:
                columns += ",due_date"
                values += ",:due_date"
            self.conn.execute(
                text(f"""INSERT INTO order_lines
              (id,organization_id,order_id,revision_id,line_number,description,quantity,
               source_quantity_text,source_unit,canonical_unit,quantity_policy,source_unit_price,source_amount{columns})
              VALUES (:id,:org,:order,:revision,:number,:description,
                      :quantity,:source,:unit,:canonical_unit,
                      CAST(:policy AS jsonb),:price,:amount{values})"""),
                {
                    "id": uuid7(),
                    "org": actor.organization_id,
                    "order": order_id,
                    "revision": revision["revision_id"],
                    "number": index,
                    "description": line.description,
                    "item_code": line.item_code,
                    "item_name": line.item_name,
                    "specification": line.specification,
                    "quantity": line.quantity.value,
                    "source": line.quantity.source_text,
                    "unit": line.quantity.source_unit,
                    "canonical_unit": line.quantity.policy.canonical_unit,
                    "policy": json.dumps(asdict(line.quantity.policy)),
                    "price": line.source_unit_price,
                    "amount": line.source_amount,
                    "due_date": line.due_date,
                },
            )

    def insert(self, actor, order_id, revision, order):
        self.conn.execute(
            text("""INSERT INTO orders
          (id,organization_id,customer_id,order_number,business_date,currency,current_revision_id,version,status)
          VALUES (:id,:org,:customer,:number,:date,:currency,:revision,1,'active')"""),
            {
                "id": order_id,
                "org": actor.organization_id,
                "customer": order.customer_id,
                "number": order.order_number,
                "date": order.business_date,
                "currency": order.currency,
                "revision": revision["revision_id"],
            },
        )
        self.insert_lines(actor, order_id, revision, order)

    def find_id(self, actor, customer_id, order_number):
        identifier = self.conn.execute(
            text(
                "SELECT id FROM orders WHERE organization_id=:org "
                "AND customer_id=:customer AND order_number=:number"
            ),
            {"org": actor.organization_id, "customer": customer_id, "number": order_number},
        ).scalar_one_or_none()
        if identifier is None:
            raise BusinessError("ORDER_NOT_FOUND", 404)
        return identifier

    def get(self, actor, order_id, lock=False):
        sql = "SELECT * FROM orders WHERE organization_id=:org AND id=:id"
        if lock:
            sql += " FOR UPDATE"
        row = (
            self.conn.execute(text(sql), {"org": actor.organization_id, "id": order_id})
            .mappings()
            .first()
        )
        if not row:
            raise BusinessError("ORDER_NOT_FOUND", 404)
        return {
            "id": str(row["id"]),
            "customer_id": str(row["customer_id"]),
            "order_number": row["order_number"],
            "business_date": row["business_date"].isoformat(),
            "currency": row["currency"],
            "revision_id": str(row["current_revision_id"]),
            "status": row["status"],
            "version": row["version"],
        }

    @staticmethod
    def line_view(row):
        return {
            "id": str(row["id"]),
            "line_number": row["line_number"],
            "material_id": str(row["material_id"]) if row.get("material_id") else None,
            "description": row["description"],
            "item_code": row.get("item_code"),
            "item_name": row.get("item_name"),
            "specification": row.get("specification"),
            "quantity": decimal_text(row["quantity"]),
            "delivered_quantity": decimal_text(row["delivered_quantity"]),
            "remaining_quantity": decimal_text(
                row["quantity"]
                - row["delivered_quantity"]
                - row.get("short_closed_quantity", Decimal(0))
            ),
            "short_closed_quantity": decimal_text(row.get("short_closed_quantity", Decimal(0))),
            **(
                {"due_date": row["due_date"].isoformat() if row["due_date"] else None}
                if "due_date" in row
                else {}
            ),
            "source_quantity_text": row["source_quantity_text"],
            "source_unit": row["source_unit"],
            "canonical_unit": row["canonical_unit"],
            "quantity_policy": row["quantity_policy"],
            "source_unit_price": row["source_unit_price"],
            "source_amount": row["source_amount"],
        }

    def lines(self, actor, revision_id):
        rows = self.conn.execute(
            text(
                "SELECT * FROM order_lines WHERE organization_id=:org "
                "AND revision_id=:revision ORDER BY line_number"
            ),
            {"org": actor.organization_id, "revision": revision_id},
        ).mappings()
        return [self.line_view(row) for row in rows]

    def material_lines(self, actor, revision_id):
        rows = self.conn.execute(
            text(
                "SELECT * FROM order_lines WHERE organization_id=:org "
                "AND revision_id=:revision ORDER BY line_number"
            ),
            {"org": actor.organization_id, "revision": revision_id},
        ).mappings()
        return [
            {
                **self.line_view(row),
                "material_id": str(row["material_id"]) if row.get("material_id") else None,
            }
            for row in rows
        ]

    def set_material_choices(self, actor, revision_id, selected):
        for choice in selected:
            self.conn.execute(
                text(
                    "UPDATE order_lines SET material_id=:material "
                    "WHERE organization_id=:org AND revision_id=:revision AND line_number=:number"
                ),
                {
                    "org": actor.organization_id,
                    "revision": revision_id,
                    "number": choice["line_number"],
                    "material": choice["material_id"],
                },
            )

    def set_material(self, actor, line_id, material_id):
        self.conn.execute(
            text(
                "UPDATE order_lines SET material_id=:material WHERE organization_id=:org AND id=:id"
            ),
            {"org": actor.organization_id, "id": line_id, "material": material_id},
        )

    def advance_version(self, actor, order_id):
        self.conn.execute(
            text("UPDATE orders SET version=version+1 WHERE organization_id=:org AND id=:id"),
            {"org": actor.organization_id, "id": order_id},
        )

    def replace_revision(self, actor, order_id, revision, order):
        self.conn.execute(
            text(
                "UPDATE orders SET current_revision_id=:revision, business_date=:date, "
                "version=version+1 WHERE organization_id=:org AND id=:id"
            ),
            {
                "revision": revision["revision_id"],
                "date": order.business_date,
                "org": actor.organization_id,
                "id": order_id,
            },
        )
        self.insert_lines(actor, order_id, revision, order)

    def set_status(self, actor, order_id, status):
        self.conn.execute(
            text(
                "UPDATE orders SET status=:status,version=version+1 "
                "WHERE organization_id=:org AND id=:id"
            ),
            {"status": status, "org": actor.organization_id, "id": order_id},
        )

    def event(self, actor, order_id, action, version, revision_id, reason):
        self.conn.execute(
            text("""INSERT INTO order_events
         (id,organization_id,order_id,action,version,revision_id,reason,actor_id)
         VALUES (:id,:org,:order,:action,:version,:revision,:reason,:actor)"""),
            {
                "id": uuid7(),
                "org": actor.organization_id,
                "order": order_id,
                "action": action,
                "version": version,
                "revision": revision_id,
                "reason": reason,
                "actor": actor.user_id,
            },
        )

    def amendments(self, actor, order_id):
        rows = self.conn.execute(
            text(
                "SELECT id,sha256,content FROM order_amendments WHERE organization_id=:org "
                "AND order_id=:order ORDER BY version DESC"
            ),
            {"org": actor.organization_id, "order": order_id},
        ).mappings()
        return [
            {"id": str(row["id"]), "sha256": row["sha256"], "content": row["content"]}
            for row in rows
        ]

    def amend(self, actor, order_id, result):
        content = result["content"]
        self.conn.execute(
            text(
                "INSERT INTO order_amendments(id,organization_id,order_id,version,"
                "actor_id,created_at,content,sha256) "
                "VALUES(:id,:org,:order,:version,:actor,:at,CAST(:content AS jsonb),:sha256)"
            ),
            {
                "id": UUID(result["id"]),
                "org": actor.organization_id,
                "order": order_id,
                "version": content["version"],
                "actor": actor.user_id,
                "at": content["confirmed_at"],
                "content": json.dumps(content),
                "sha256": result["sha256"],
            },
        )
        for row in content["lines"]:
            self.conn.execute(
                text(
                    "UPDATE order_lines SET quantity=:quantity,due_date=:due "
                    "WHERE organization_id=:org "
                    "AND order_id=:order AND id=:id"
                ),
                {
                    "org": actor.organization_id,
                    "order": order_id,
                    "id": UUID(row["line_id"]),
                    "quantity": Decimal(row["after"]["quantity"]),
                    "due": row["after"]["due_date"],
                },
            )
        self.advance_version(actor, order_id)

    def has_delivery(self, actor, revision_id):
        return self.conn.execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM order_lines "
                "WHERE organization_id=:org AND revision_id=:revision "
                "AND (delivered_quantity>0 OR short_closed_quantity>0))"
            ),
            {"org": actor.organization_id, "revision": revision_id},
        ).scalar_one()

    def open_lines(
        self,
        actor,
        customer_id,
        cursor,
        limit,
        status,
        due_filter="all",
        sort="newest",
        as_of=None,
        due_on=None,
    ):
        params = {
            "org": actor.organization_id,
            "status": "active" if status == "all" else status,
            "limit": limit + 1,
        }
        conditions = (
            ""
            if status == "all"
            else " AND l.quantity>l.delivered_quantity+l.short_closed_quantity"
        )
        if customer_id:
            conditions += " AND o.customer_id=:customer"
            params["customer"] = customer_id
        day = date.fromisoformat(as_of) if as_of else date.today()
        params.update(day=day, end=day + timedelta(days=7))
        due_conditions = {
            "all": "",
            "overdue": " AND l.due_date<:day",
            "today": " AND l.due_date=:day",
            "next7": " AND l.due_date>:day AND l.due_date<=:end",
            "undated": " AND l.due_date IS NULL",
        }
        conditions += due_conditions[due_filter]
        if due_on:
            conditions += " AND l.due_date=:due_on"
            params["due_on"] = date.fromisoformat(due_on)
        scoped = due_filter != "all" or sort != "newest" or due_on is not None
        scope = hashlib.sha256(
            json.dumps(
                [str(customer_id), status, due_filter, sort, day.isoformat(), due_on]
            ).encode()
        ).hexdigest()[:16]
        if cursor and scoped:
            try:
                value = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
                if value["scope"] != scope:
                    raise ValueError
                params["cursor_id"] = UUID(value["id"])
                params["cursor_line"] = int(value["line"])
                params["cursor_due"] = date.fromisoformat(value["due"])
                if params["cursor_line"] < 1:
                    raise ValueError
            except ValueError, TypeError, KeyError, UnicodeError:
                raise BusinessError("INVALID_CURSOR", field="cursor") from None
            tie = "(o.id<:cursor_id OR (o.id=:cursor_id AND l.line_number>:cursor_line))"
            conditions += (
                (
                    " AND (COALESCE(l.due_date,DATE '9999-12-31')>:cursor_due OR "
                    "(COALESCE(l.due_date,DATE '9999-12-31')=:cursor_due AND " + tie + "))"
                )
                if sort == "due_date"
                else " AND " + tie
            )
        elif cursor:
            try:
                identifier, position = base64.urlsafe_b64decode(cursor.encode()).decode().split(":")
                params["cursor_id"], params["cursor_line"] = UUID(identifier), int(position)
                if params["cursor_line"] < 1:
                    raise ValueError
            except ValueError, UnicodeError:
                raise BusinessError("INVALID_CURSOR", field="cursor") from None
            conditions += (
                " AND (o.id<:cursor_id OR (o.id=:cursor_id AND l.line_number>:cursor_line))"
            )
        rows = list(
            self.conn.execute(
                text(
                    """SELECT l.*, o.order_number,o.business_date,o.version,
          o.customer_id,c.full_name AS customer_name FROM orders o
          JOIN order_lines l ON l.organization_id=o.organization_id
           AND l.revision_id=o.current_revision_id
          JOIN customers c ON c.organization_id=o.organization_id AND c.id=o.customer_id
          WHERE o.organization_id=:org AND o.status=:status"""
                    + conditions
                    + (
                        " ORDER BY l.due_date ASC NULLS LAST,o.id DESC,l.line_number LIMIT :limit"
                        if sort == "due_date"
                        else " ORDER BY o.id DESC,l.line_number LIMIT :limit"
                    )
                ),
                params,
            ).mappings()
        )
        more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = None
        if more:
            last = rows[-1]
            token = (
                json.dumps(
                    {
                        "scope": scope,
                        "id": str(last["order_id"]),
                        "line": last["line_number"],
                        "due": last["due_date"].isoformat() if last["due_date"] else "9999-12-31",
                    }
                )
                if scoped
                else f"{last['order_id']}:{last['line_number']}"
            )
            next_cursor = base64.urlsafe_b64encode(token.encode()).decode()
        return {
            "items": [
                {
                    **self.line_view(row),
                    "order_id": str(row["order_id"]),
                    "order_number": row["order_number"],
                    "business_date": row["business_date"].isoformat(),
                    "customer_id": str(row["customer_id"]),
                    "customer_name": row["customer_name"],
                    "version": row["version"],
                }
                for row in rows
            ],
            "next_cursor": next_cursor,
        }

    def apply_closure(self, actor, order_id, line_id, delta):
        values = {"org": actor.organization_id, "order": order_id, "line": line_id, "delta": delta}
        result = self.conn.execute(
            text("""UPDATE order_lines SET short_closed_quantity=short_closed_quantity+:delta
            WHERE organization_id=:org AND order_id=:order AND id=:line"""),
            values,
        )
        if result.rowcount != 1:
            raise BusinessError("DELIVERY_SOURCE_CONFLICT", 409)
        self.conn.execute(
            text("UPDATE orders SET version=version+1 WHERE organization_id=:org AND id=:order"),
            values,
        )
