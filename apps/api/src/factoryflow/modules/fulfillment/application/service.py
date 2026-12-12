from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import BusinessError, CommandJournal
from factoryflow.modules.customers.public import CustomerAccess
from factoryflow.modules.fulfillment.application.adjustments import AdjustmentService
from factoryflow.modules.fulfillment.domain.delivery import (
    prepare_delivery,
    prepare_sources,
    void_reason,
)
from factoryflow.modules.inventory.public import InventoryDeliveryEffects
from factoryflow.modules.orders.public import FulfillmentOrders
from factoryflow.modules.statements.public import StatementDeliveryEffects


@dataclass
class DeliveryWork:
    deliveries: object
    orders: FulfillmentOrders
    customers: CustomerAccess
    journal: CommandJournal
    statements: StatementDeliveryEffects | None = None
    inventory: InventoryDeliveryEffects | None = None


class DeliveryService:
    def __init__(self, transaction):
        self.transaction = transaction
        self.adjustments = AdjustmentService(transaction)

    def create(self, actor, key, payload):
        actor.require_write()
        requests = prepare_sources(payload)
        request = requests[0]
        fingerprint = (
            request.payload() if len(requests) == 1 else {"orders": [r.payload() for r in requests]}
        )
        with self.transaction() as work:
            prior = work.journal.claim(actor, "delivery.create", key, fingerprint)
            if prior is not None:
                return prior
            if work.inventory is not None:
                work.inventory.lock(actor)
            orders, lines = [], []
            for source in requests:
                current = work.orders.lock(actor, source.order_id)
                selected = work.orders.source(
                    actor,
                    current,
                    source.customer_id,
                    source.revision_id,
                    source.expected_version,
                    source.quantities,
                )
                orders.append(current)
                lines.extend(
                    {**row, "order_id": current["id"], "revision_id": current["revision_id"]}
                    for row in selected
                )
            customer = work.customers.require(actor, request.customer_id)
            identifier = uuid7()
            work.deliveries.insert(actor, identifier, request, orders, customer, lines)
            for current, source in zip(orders, requests, strict=True):
                work.orders.apply(actor, current, source.quantities)
            return self._post(work, actor, identifier, request, lines, "delivery.create", key)

    @staticmethod
    def _post(work, actor, identifier, request, lines, command, key):
        if work.inventory is not None:
            snapshots = work.inventory.on_create(
                actor,
                {"id": identifier, "delivery_date": request.delivery_date},
                lines,
                {
                    "mode": request.inventory_mode,
                    "shortage_confirmed": request.confirm_inventory_shortage,
                },
            )
            work.deliveries.inventory_snapshots(actor, identifier, snapshots)
        work.deliveries.action(actor, identifier, "create", None, None)
        result = work.deliveries.get(actor, identifier, inventory=True)
        work.journal.audit(actor, command, identifier)
        work.journal.finish(actor, command, key, result)
        return result

    def replace(self, actor, key, identifier, payload):
        actor.require_write()
        reason = void_reason(payload.get("reason"))
        with self.transaction() as work:
            original = work.deliveries.get(actor, identifier, inventory=True)
            source = next(
                (
                    row
                    for row in original["lines"]
                    if row["order_line_id"] == str(payload.get("order_line_id"))
                ),
                None,
            )
            if not source or original["replaces_delivery_id"]:
                raise BusinessError("REPLACEMENT_SOURCE_INVALID", 409)
            request = prepare_delivery(
                {
                    **payload,
                    "customer_id": original["customer_id"],
                    "order_id": source["order_id"],
                    "revision_id": source["revision_id"],
                    "lines": [payload],
                }
            )
            prior = work.journal.claim(
                actor,
                "delivery.replace",
                key,
                {**request.payload(), "original": str(identifier), "reason": reason},
            )
            if prior is not None:
                return prior
            if work.inventory is not None:
                work.inventory.lock(actor)
            customer = work.customers.lock(actor, request.customer_id)
            order = work.orders.lock(actor, request.order_id)
            current = work.deliveries.get(actor, identifier, lock=True)
            if (
                current["status"] != "active"
                or request.delivery_date.isoformat() < current["delivery_date"]
            ):
                raise BusinessError("REPLACEMENT_SOURCE_INVALID", 409)
            if current["version"] != request.expected_version:
                raise BusinessError("VERSION_CONFLICT", 409)
            line_id = source["order_line_id"]
            amount = request.quantities[line_id]
            line = work.orders.replacement_line(actor, order, request.revision_id, line_id, amount)
            if Decimal(amount) + work.deliveries.replaced(actor, identifier, line_id) > Decimal(
                source["quantity"]
            ):
                raise BusinessError("REPLACEMENT_EXCEEDS_SOURCE", 409)
            child = uuid7()
            work.deliveries.insert(
                actor,
                child,
                request,
                [order],
                customer,
                [line],
                replacement={"original": identifier, "reason": reason},
            )
            return self._post(work, actor, child, request, [line], "delivery.replace", key)

    def void(self, actor, key, identifier, expected, reason, *, replacement=False):
        command = "delivery.void_replacement" if replacement else "delivery.void"
        actor.require_write()
        reason = void_reason(reason)
        if type(expected) is not int or expected < 1:
            raise BusinessError("INVALID_INPUT")
        with self.transaction() as work:
            prior = work.journal.claim(
                actor,
                command,
                key,
                {"id": str(identifier), "expected_version": expected, "reason": reason},
            )
            if prior is not None:
                return prior
            if work.inventory is not None:
                work.inventory.lock(actor)
            initial = work.deliveries.get(actor, identifier)
            if bool(initial["replaces_delivery_id"]) != replacement:
                raise BusinessError("DELIVERY_KIND_MISMATCH", 409)
            work.customers.lock(actor, UUID(initial["customer_id"]))
            # Lock the order before delivery. Re-read after locking to observe a competing void.
            orders = [
                work.orders.lock(actor, UUID(order_id))
                for order_id in sorted({line["order_id"] for line in initial["lines"]})
            ]
            delivery = work.deliveries.get(actor, identifier, lock=True)
            if delivery["status"] != "active":
                raise BusinessError("DELIVERY_NOT_ACTIVE", 409)
            if delivery["version"] != expected:
                raise BusinessError("VERSION_CONFLICT", 409)
            if work.deliveries.adjustments.returned(actor, [identifier]):
                raise BusinessError("DELIVERY_HAS_RETURNS", 409)
            if work.deliveries.has_replacements(actor, identifier):
                raise BusinessError("DELIVERY_HAS_REPLACEMENTS", 409)
            original = work.deliveries.create_action(actor, identifier)
            if work.statements is not None:
                work.statements.on_void(actor, identifier, reason)
            if work.inventory is not None:
                work.inventory.on_void(actor, identifier, reason)
            if not delivery["replaces_delivery_id"]:
                for current in orders:
                    quantities = {
                        line["order_line_id"]: line["quantity"]
                        for line in delivery["lines"]
                        if line["order_id"] == current["id"]
                    }
                    work.orders.apply(actor, current, quantities, reverse=True, reason=reason)
            work.deliveries.mark_void(actor, identifier, reason)
            work.deliveries.action(actor, identifier, "void", original, reason)
            result = work.deliveries.get(actor, identifier, inventory=True)
            work.journal.audit(actor, command, identifier)
            work.journal.finish(actor, command, key, result)
            return result

    def detail(self, actor, identifier):
        with self.transaction() as work:
            delivery = work.deliveries.get(actor, identifier, inventory=True)
            if not delivery["replaces_delivery_id"]:
                children = work.deliveries.replacement_history(actor, identifier)
                if children:
                    delivery["replacements"] = children
            return delivery

    def list(self, actor, customer_id=None, cursor=None, limit=50, order_id=None):
        if not 1 <= limit <= 100:
            raise BusinessError("INVALID_INPUT")
        with self.transaction() as work:
            return work.deliveries.list(actor, customer_id, cursor, limit, order_id)
