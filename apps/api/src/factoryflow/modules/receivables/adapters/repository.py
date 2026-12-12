"""SQL persistence, using the caller transaction and statement lock."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import BusinessError
from sqlalchemy import text


def serial(row):
    return {
        k: format(v, "f")
        if isinstance(v, Decimal)
        else str(v)
        if isinstance(v, UUID)
        else v.isoformat()
        if isinstance(v, (date, datetime))
        else v
        for k, v in row.items()
        if k != "organization_id"
    }


class ReceivableRepository:
    def __init__(self, conn):
        self.conn = conn

    def params(self, actor, identifier):
        return {"org": actor.organization_id, "id": identifier}

    def downstream(self, actor, identifier):
        return self.conn.execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM receivable_entries "
                "WHERE organization_id=:org AND statement_id=:id)"
            ),
            self.params(actor, identifier),
        ).scalar_one()

    def get(self, actor, identifier):
        row = (
            self.conn.execute(
                text(
                    "SELECT r.*,s.customer_name,s.period_start,s.period_end,"
                    "r.amount-r.received AS remaining,"
                    "(r.due_on<CURRENT_DATE AND r.amount>r.received) AS overdue "
                    "FROM receivables r JOIN statements s ON s.organization_id=r.organization_id "
                    "AND s.id=r.statement_id WHERE r.organization_id=:org AND r.statement_id=:id"
                ),
                self.params(actor, identifier),
            )
            .mappings()
            .first()
        )
        if row is None:
            raise BusinessError("RECEIVABLE_NOT_FOUND", 404)
        return serial(row)

    def lock(self, actor, identifier, customer):
        row = (
            self.conn.execute(
                text(
                    "SELECT customer_id,status FROM statements "
                    "WHERE organization_id=:org AND id=:id FOR UPDATE"
                ),
                self.params(actor, identifier),
            )
            .mappings()
            .first()
        )
        if row is None or str(row["customer_id"]) != str(customer):
            raise BusinessError("RECEIVABLE_NOT_FOUND", 404)
        if row["status"] != "confirmed":
            raise BusinessError("RECEIVABLE_NOT_FORMAL", 409)
        return self.get(actor, identifier)

    def listing(self, actor, customer, currency, cursor, limit):
        ids = (
            self.conn.execute(
                text(
                    "SELECT statement_id FROM receivables "
                    "WHERE organization_id=:org AND customer_id=:customer AND currency=:currency "
                    "AND (CAST(:cursor AS uuid) IS NULL OR statement_id>CAST(:cursor AS uuid)) "
                    "ORDER BY statement_id LIMIT :limit"
                ),
                {
                    "org": actor.organization_id,
                    "customer": customer,
                    "currency": currency,
                    "cursor": cursor,
                    "limit": limit + 1,
                },
            )
            .scalars()
            .all()
        )
        totals = (
            self.conn.execute(
                text(
                    "SELECT COALESCE(sum(amount),0) AS amount,"
                    "COALESCE(sum(received),0) AS received,COALESCE(sum(refunded),0) AS refunded,"
                    "COALESCE(sum(invoiced),0) AS invoiced,"
                    "COALESCE(sum(amount-received),0) AS remaining "
                    "FROM receivables WHERE organization_id=:org AND customer_id=:customer "
                    "AND currency=:currency"
                ),
                {"org": actor.organization_id, "customer": customer, "currency": currency},
            )
            .mappings()
            .one()
        )
        return {
            "items": [self.get(actor, i) for i in ids[:limit]],
            "next_cursor": str(ids[limit - 1]) if len(ids) > limit else None,
            "totals": serial(totals),
            "currency": currency,
        }

    def open_balances(self, actor, cursor, limit):
        rows = (
            self.conn.execute(
                text(
                    "SELECT r.statement_id,r.customer_id,s.customer_name,"
                    "s.period_start,s.period_end,r.currency,r.due_on,"
                    "r.amount-r.received AS remaining "
                    "FROM receivables r JOIN statements s ON s.organization_id=r.organization_id "
                    "AND s.id=r.statement_id WHERE r.organization_id=:org AND s.status='confirmed' "
                    "AND r.amount>r.received "
                    "AND (CAST(:cursor AS uuid) IS NULL OR r.statement_id>CAST(:cursor AS uuid)) "
                    "ORDER BY r.statement_id LIMIT :limit"
                ),
                {"org": actor.organization_id, "cursor": cursor, "limit": limit + 1},
            )
            .mappings()
            .all()
        )
        return {
            "items": [serial(row) for row in rows[:limit]],
            "next_cursor": str(rows[limit - 1]["statement_id"]) if len(rows) > limit else None,
        }

    def entries(self, actor, identifier):
        return [
            serial(r)
            for r in self.conn.execute(
                text(
                    "SELECT * FROM receivable_entries "
                    "WHERE organization_id=:org AND statement_id=:id ORDER BY created_at,id"
                ),
                self.params(actor, identifier),
            ).mappings()
        ]

    def terms(self, actor, identifier, body):
        self.conn.execute(
            text(
                "UPDATE receivables SET due_on=:due,terms=:terms,"
                "terms_actor_id=:actor,terms_recorded_at=now() WHERE organization_id=:org "
                "AND statement_id=:id"
            ),
            self.params(actor, identifier)
            | {"due": body["due_on"], "terms": body["terms"], "actor": actor.user_id},
        )

    def add(self, actor, identifier, body):
        entry_id = uuid7()
        self.conn.execute(
            text(
                "INSERT INTO receivable_entries(organization_id,id,statement_id,"
                "customer_id,kind,amount,occurred_on,reference,reason,reverses_id,actor_id) "
                "VALUES(:org,:entry,:id,:customer_id,:kind,:amount,:occurred_on,:reference,"
                ":reason,:reverses_id,:actor)"
            ),
            self.params(actor, identifier) | body | {"entry": entry_id, "actor": actor.user_id},
        )
        return entry_id
