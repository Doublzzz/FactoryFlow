"""Chat preparation receipts reuse the immutable command journal, without new schema."""

from collections import Counter
from uuid import UUID

from factoryflow.kernel.contracts import BusinessError
from factoryflow.kernel.quantity import QuantityError, confirm_quantity
from factoryflow.modules.orders.application.dual_read import canonical_item_code
from factoryflow.platform.database import Journal
from sqlalchemy import text


class ChatRepository:
    def __init__(self, conn):
        self.conn = conn
        # Never share its mutable digest with OrderWork.journal.
        self.journal = Journal(conn)

    def lock(self, actor, source_id):
        self.conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"{actor.organization_id}:chat.source:{source_id}"},
        )

    def now(self):
        return self.conn.execute(text("SELECT clock_timestamp()")).scalar_one()

    def first_preview(self, actor, source_id):
        # One source lock serializes the very first disclosure across clients and chats.
        return self.conn.execute(
            text("""SELECT result FROM command_results
                WHERE organization_id=:org AND command_type='chat.prepare'
                AND result->>'source_id'=:source
                ORDER BY CAST(result->>'created_at' AS timestamptz), idempotency_key LIMIT 1"""),
            {"org": actor.organization_id, "source": str(source_id)},
        ).scalar_one_or_none()

    def save(self, actor, command, key, payload, result):
        prior = self.journal.claim(actor, command, key, payload)
        if prior is not None:
            raise BusinessError("CHAT_ALREADY_CONFIRMED", 409)
        self.journal.finish(actor, command, key, result)
        self.journal.audit(actor, command, key)

    def get(self, actor, prepared_id, client, conversation_id):
        result = self.journal.read_result(actor, "chat.prepare", prepared_id)
        if (
            result is None
            or result["actor_id"] != str(actor.user_id)
            or result["client"] != client
            or result["conversation_id"] != conversation_id
        ):
            raise BusinessError("CHAT_PREPARED_NOT_FOUND", 404)
        return result

    def latest(self, actor, source_id, client, conversation_id):
        return self.conn.execute(
            text("""SELECT result FROM command_results
              WHERE organization_id=:org AND command_type='chat.prepare'
              AND result->>'actor_id'=:actor AND result->>'source_id'=:source
              AND result->>'client'=:client AND result->>'conversation_id'=:conversation
              ORDER BY CAST(result->>'created_at' AS timestamptz) DESC,
                idempotency_key DESC LIMIT 1"""),
            {
                "org": actor.organization_id,
                "actor": str(actor.user_id),
                "source": str(source_id),
                "client": client,
                "conversation": conversation_id,
            },
        ).scalar_one_or_none()

    def confirmation(self, actor, prepared_id):
        return self.journal.read_result(actor, "chat.confirm", prepared_id)

    def imported(self, actor, source_id):
        return self.conn.execute(
            text(
                "SELECT order_id FROM source_imports WHERE organization_id=:org AND source_id=:id"
            ),
            {"org": actor.organization_id, "id": UUID(str(source_id))},
        ).scalar_one_or_none()

    def matching_customers(self, actor, full_name):
        # Read-only identity projection, always organization scoped and exact.
        return list(
            self.conn.execute(
                text("SELECT id FROM customers WHERE organization_id=:org AND full_name=:name"),
                {"org": actor.organization_id, "name": full_name},
            ).scalars()
        )

    def context(self, actor, customer_id, order_number, lines=None, *, compare_item_codes=False):
        if not customer_id:
            return {}, [], {}

        def item_key(code, description):
            return canonical_item_code(code) if compare_item_codes and code else code or description

        rows = self.conn.execute(
            text("""SELECT l.item_code, l.description, l.source_unit, o.status
              FROM orders o JOIN order_lines l ON l.organization_id=o.organization_id
                AND l.revision_id=o.current_revision_id
              WHERE o.organization_id=:org AND o.customer_id=:customer
              FOR SHARE OF o,l"""),
            {"org": actor.organization_id, "customer": UUID(str(customer_id))},
        ).mappings()
        units, historical_codes = {}, {}
        requested_codes = (
            {
                canonical_item_code(line["item_code"])
                for line in lines or []
                if line.get("item_code")
            }
            if compare_item_codes
            else set()
        )
        for row in rows:
            code = row["item_code"]
            key = item_key(code, row["description"])
            if code and key in requested_codes and row["status"] == "active":
                historical_codes.setdefault(key, set()).add(code)
            if row["source_unit"] is not None:
                units.setdefault(key, set()).add(row["source_unit"])
        duplicates = list(
            self.conn.execute(
                text("""SELECT order_number FROM orders o WHERE organization_id=:org
              AND customer_id=:customer AND order_number=:number AND status='active'
              AND EXISTS (SELECT 1 FROM order_lines l WHERE l.organization_id=o.organization_id
                AND l.revision_id=o.current_revision_id
                AND l.delivered_quantity+l.short_closed_quantity<l.quantity)"""),
                {
                    "org": actor.organization_id,
                    "customer": UUID(str(customer_id)),
                    "number": order_number or "",
                },
            ).scalars()
        )
        if lines:
            try:
                expected = Counter(
                    (
                        item_key(line.get("item_code"), line.get("description")),
                        confirm_quantity(line.get("quantity"), line.get("unit")).value,
                        confirm_quantity("1", line.get("unit")).policy.canonical_unit
                        or line.get("unit"),
                    )
                    for line in lines
                )
            except QuantityError:
                expected = None
            if expected:
                pending = self.conn.execute(
                    text("""SELECT o.order_number, l.item_code, l.description,
                        l.quantity-l.delivered_quantity-l.short_closed_quantity AS quantity,
                        COALESCE(l.canonical_unit,l.source_unit) AS unit
                        FROM orders o JOIN order_lines l ON l.organization_id=o.organization_id
                          AND l.revision_id=o.current_revision_id
                        WHERE o.organization_id=:org AND o.customer_id=:customer
                          AND o.status='active'
                          AND l.delivered_quantity+l.short_closed_quantity<l.quantity"""),
                    {"org": actor.organization_id, "customer": UUID(str(customer_id))},
                ).mappings()
                signatures = {}
                for row in pending:
                    signatures.setdefault(row["order_number"], Counter())[
                        (
                            item_key(row["item_code"], row["description"]),
                            row["quantity"],
                            row["unit"],
                        )
                    ] += 1
                duplicates.extend(
                    number
                    for number, signature in signatures.items()
                    if signature == expected and number not in duplicates
                )
        selected_codes = {
            key: key if key in values else min(values) for key, values in historical_codes.items()
        }
        return units, duplicates, selected_codes

    def recent(self, actor, limit):
        return list(
            self.conn.execute(
                text("""SELECT r.result || jsonb_build_object(
                'order_number',o.order_number,'customer_name',c.full_name) AS result
              FROM command_results r JOIN orders o ON o.organization_id=r.organization_id
                AND o.id=CAST(r.result->>'order_id' AS uuid)
              JOIN customers c ON c.organization_id=o.organization_id AND c.id=o.customer_id
              WHERE r.organization_id=:org AND r.command_type='chat.confirm'
              ORDER BY r.created_at DESC,r.idempotency_key DESC LIMIT :limit"""),
                {"org": actor.organization_id, "limit": limit},
            ).scalars()
        )
