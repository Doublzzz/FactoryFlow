"""Stay in the enclosing business transaction. All quantities remain Decimal or text."""

from decimal import Decimal
from uuid import UUID

from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text


class Adjustments:
    def __init__(self, conn):
        self.conn = conn

    def add(self, actor, identifier, order, payload, delivery_id=None):
        self.conn.execute(
            text("""INSERT INTO fulfillment_adjustments
         (organization_id,id,kind,order_id,revision_id,order_line_id,delivery_id,
          quantity,business_date,restock,reason,actor_id)
         VALUES(:org,:id,:kind,:order,:revision,:order_line_id,:delivery,:quantity,
         :business_date,:restock,:reason,:actor)"""),
            {
                **payload,
                "org": actor.organization_id,
                "id": identifier,
                "actor": actor.user_id,
                "kind": payload["purpose"] if delivery_id else "short_close",
                "order": order["id"],
                "revision": order["revision_id"],
                "delivery": delivery_id,
                "restock": payload.get("restock", False),
                "quantity": Decimal(payload["quantity"]),
            },
        )
        return self.get(actor, identifier)

    def reverse(self, actor, identifier, payload):
        self.conn.execute(
            text("""INSERT INTO fulfillment_reversals
        (organization_id,adjustment_id,actor_id,reason,business_date)
        VALUES(:org,:id,:actor,:reason,:business_date)"""),
            {**payload, "org": actor.organization_id, "id": identifier, "actor": actor.user_id},
        )
        return self.get(actor, identifier)

    def get(self, actor, identifier):
        rows = self.list(actor, id=identifier)
        if not rows:
            raise BusinessError("ADJUSTMENT_NOT_FOUND", 404)
        return rows[0]

    def list(self, actor, *, id=None, order_id=None, delivery_id=None):
        if id:
            condition, value = "a.id=:id", id
        elif order_id:
            condition, value = "a.order_id=:id AND a.kind='short_close'", order_id
        elif delivery_id:
            condition, value = "a.delivery_id=:id", delivery_id
        else:
            raise ValueError("An owning source is required")
        rows = self.conn.execute(
            text(
                """SELECT a.*,r.actor_id AS reverse_actor, r.created_at AS reverse_at,
          r.business_date AS reverse_date,r.reason AS reverse_reason
          FROM fulfillment_adjustments a LEFT JOIN fulfillment_reversals r ON
          r.organization_id=a.organization_id AND r.adjustment_id=a.id
          WHERE a.organization_id=:org AND """
                + condition
                + " ORDER BY a.id DESC"
            ),
            {"org": actor.organization_id, "id": value},
        ).mappings()
        return [
            {
                "id": str(row["id"]),
                "kind": row["kind"],
                "order_id": str(row["order_id"]),
                "revision_id": str(row["revision_id"]),
                "order_line_id": str(row["order_line_id"]),
                "delivery_id": str(row["delivery_id"]) if row["delivery_id"] else None,
                "business_date": row["business_date"].isoformat(),
                "quantity": format(row["quantity"], "f"),
                "restock": row["restock"],
                "reason": row["reason"],
                "actor_id": str(row["actor_id"]),
                "created_at": row["created_at"].isoformat(),
                "reversal": (
                    {
                        "business_date": row["reverse_date"].isoformat(),
                        "reason": row["reverse_reason"],
                        "actor_id": str(row["reverse_actor"]),
                        "created_at": row["reverse_at"].isoformat(),
                    }
                    if row["reverse_actor"]
                    else None
                ),
            }
            for row in rows
        ]

    def returned(self, actor, delivery_ids, *, for_billing=False):
        if not delivery_ids:
            return {}
        rows = self.conn.execute(
            text("""SELECT delivery_id,order_line_id,sum(quantity) AS amount
          FROM active_fulfillment_adjustments WHERE organization_id=:org AND delivery_id=ANY(:ids)
          AND (NOT :for_billing OR kind='return')
          GROUP BY delivery_id,order_line_id"""),
            {
                "org": actor.organization_id,
                "ids": [UUID(str(x)) for x in delivery_ids],
                "for_billing": for_billing,
            },
        ).mappings()
        return {(str(row["delivery_id"]), str(row["order_line_id"])): row["amount"] for row in rows}
