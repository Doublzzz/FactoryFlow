"""Return and short-close commands, each with an append-only reversal."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import confirm_quantity
from factoryflow.modules.fulfillment.domain.delivery import void_reason


def changes(payload, *, reverse=False):
    try:
        day = date.fromisoformat(payload["business_date"])
        if day.isoformat() != payload["business_date"]:
            raise ValueError
        result = {"reason": void_reason(payload["reason"]), "business_date": day.isoformat()}
        if not reverse:
            amount = confirm_quantity(payload["quantity"], None)
            if amount.value <= 0:
                raise BusinessError("DELIVERY_INVALID_LINES")
            result.update(
                order_line_id=str(UUID(str(payload["order_line_id"]))), quantity=amount.canonical
            )
        return result
    except (KeyError, TypeError, ValueError) as error:
        if hasattr(error, "code"):
            raise
        raise BusinessError("INVALID_INPUT") from None


class AdjustmentService:
    def __init__(self, transaction):
        self.transaction = transaction

    def history(self, actor, *, order_id=None, delivery_id=None):
        with self.transaction() as work:
            return work.deliveries.adjustments.list(
                actor, order_id=order_id, delivery_id=delivery_id
            )

    def close(self, actor, key, order_id, payload):
        actor.require_write()
        body = changes(payload)
        expected = payload.get("expected_version")
        if type(expected) is not int or expected < 1:
            raise BusinessError("INVALID_INPUT")
        with self.transaction() as work:
            command = "delivery.short_close"
            prior = work.journal.claim(
                actor,
                command,
                key,
                {**body, "order_id": str(order_id), "expected_version": expected},
            )
            if prior is not None:
                return prior
            order = work.orders.lock(actor, order_id)
            line_id = body["order_line_id"]
            work.orders.source(
                actor,
                order,
                order["customer_id"],
                order["revision_id"],
                expected,
                {line_id: body["quantity"]},
            )
            result = work.deliveries.adjustments.add(actor, uuid7(), order, body)
            work.orders.apply_closure(actor, order, line_id, body["quantity"], body["reason"])
            return self._finish(work, actor, command, key, result)

    @staticmethod
    def _line(delivery, line_id):
        for line in delivery["lines"]:
            if line["order_line_id"] == line_id:
                return line
        raise BusinessError("DELIVERY_SOURCE_CONFLICT", 409)

    def receive(self, actor, key, delivery_id, payload):
        actor.require_write()
        body = changes(payload)
        if type(payload.get("restock")) is not bool:
            raise BusinessError("INVALID_INPUT")
        body["restock"] = payload["restock"]
        body["purpose"] = payload.get("purpose", "return")
        if body["purpose"] not in ("return", "exchange"):
            raise BusinessError("INVALID_INPUT", field="purpose")
        command = "delivery.return"
        with self.transaction() as work:
            prior = work.journal.claim(
                actor, command, key, {**body, "delivery_id": str(delivery_id)}
            )
            if prior is not None:
                return prior
            work.inventory.lock(actor)
            initial = work.deliveries.get(actor, delivery_id)
            work.customers.lock(actor, UUID(initial["customer_id"]))
            line_id = body["order_line_id"]
            order = work.orders.lock(actor, UUID(self._line(initial, line_id)["order_id"]))
            current = work.deliveries.get(actor, delivery_id, lock=True, inventory=True)
            if (
                current["status"] != "active"
                or current["replaces_delivery_id"]
                or body["business_date"] < current["delivery_date"]
            ):
                raise BusinessError("RETURN_SOURCE_INVALID", 409)
            line = self._line(current, line_id)
            qty = Decimal(body["quantity"])
            if line["quantity_policy"]["mode"] == "INTEGER_ONLY" and qty != qty.to_integral_value():
                raise BusinessError("UNIT_REQUIRES_INTEGER_QUANTITY")
            records = work.deliveries.adjustments
            prior_qty = records.returned(actor, [delivery_id]).get((str(delivery_id), line_id), 0)
            available = Decimal(line["quantity"]) - prior_qty
            if qty > available:
                raise BusinessError("RETURN_EXCEEDS_DELIVERY", 409)
            if body["purpose"] == "return":
                credited = (
                    records.returned(actor, [delivery_id], for_billing=True).get(
                        (str(delivery_id), line_id), 0
                    )
                    if prior_qty
                    else 0
                )
                used = work.statements.claimed(actor, delivery_id, line_id)
                if qty + credited + used > Decimal(line["quantity"]):
                    raise BusinessError("RETURN_HAS_STATEMENT_CLAIMS", 409)
            result = records.add(actor, uuid7(), order, body, delivery_id)
            work.inventory.on_return(actor, result, line["inventory"])
            return self._finish(work, actor, command, key, result)

    def reverse(self, actor, key, identifier, payload):
        actor.require_write()
        body = changes(payload, reverse=True)
        command = "delivery.reverse_adjustment"
        with self.transaction() as work:
            prior = work.journal.claim(actor, command, key, {**body, "id": str(identifier)})
            if prior is not None:
                return prior
            records = work.deliveries.adjustments
            initial = records.get(actor, identifier)
            if initial["delivery_id"]:
                work.inventory.lock(actor)
                source = work.deliveries.get(actor, UUID(initial["delivery_id"]))
                work.customers.lock(actor, UUID(source["customer_id"]))
            order = work.orders.lock(actor, UUID(initial["order_id"]))
            current = records.get(actor, identifier)
            if current["reversal"]:
                raise BusinessError("ADJUSTMENT_ALREADY_REVERSED", 409)
            if body["business_date"] < current["business_date"]:
                raise BusinessError("REVERSAL_PREDATES_SOURCE", 409)
            result = records.reverse(actor, identifier, body)
            if current["kind"] == "short_close":
                work.orders.apply_closure(
                    actor,
                    order,
                    current["order_line_id"],
                    current["quantity"],
                    body["reason"],
                    reverse=True,
                )
            else:
                delivery = work.deliveries.get(
                    actor, UUID(current["delivery_id"]), lock=True, inventory=True
                )
                line = self._line(delivery, current["order_line_id"])
                work.inventory.on_return(actor, result, line["inventory"], reverse=True)
            return self._finish(work, actor, command, key, result)

    @staticmethod
    def _finish(work, actor, command, key, result):
        work.journal.audit(actor, command, UUID(result["id"]))
        work.journal.finish(actor, command, key, result)
        return result
