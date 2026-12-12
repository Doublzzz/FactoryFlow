"""Human-authorized, whole-statement lightweight finance commands."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.receivables.domain.amounts import money


@dataclass
class ReceivableWork:
    receivables: object
    customers: object
    journal: object


class ReceivableEffects:
    def __init__(self, repository):
        self.repository = repository

    def downstream(self, actor, identifier):
        return self.repository.downstream(actor, identifier)


class Receivables:
    def __init__(self, transaction, read_transaction):
        self.transaction, self.read_transaction = transaction, read_transaction

    def detail(self, actor, identifier):
        with self.read_transaction() as work:
            return work.receivables.get(actor, identifier) | {
                "entries": work.receivables.entries(actor, identifier)
            }

    def listing(self, actor, customer, currency, cursor=None, limit=50):
        with self.read_transaction() as work:
            work.customers.require(actor, customer)
            return work.receivables.listing(actor, customer, currency, cursor, limit)

    def open_balances(self, actor, cursor=None, limit=50):
        with self.read_transaction() as work:
            return work.receivables.open_balances(actor, cursor, limit)

    def command(self, actor, key, identifier, action, body):
        actor.require_write()
        body = {**body}
        command = "receivable." + action
        with self.transaction() as work:
            prior = work.journal.claim(actor, command, key, {"id": str(identifier), **body})
            if prior is not None:
                return prior
            # Same customer -> statement lock order as formal settlement/correction.
            work.customers.lock(actor, body["customer_id"])
            current = work.receivables.lock(actor, identifier, body["customer_id"])
            if action == "terms":
                if current["terms"] is not None:
                    raise BusinessError("RECEIVABLE_TERMS_FIXED", 409)
                try:
                    body["due_on"] = date.fromisoformat(body["due_on"]) if body["due_on"] else None
                except ValueError:
                    raise BusinessError("INVALID_INPUT") from None
                body["terms"] = body["terms"].strip()
                if not body["terms"]:
                    raise BusinessError("INVALID_INPUT")
                work.receivables.terms(actor, identifier, body)
                entry_id = identifier
            else:
                body["amount"] = money(body["amount"])
                body["kind"] = action
                body["reference"], body["reason"] = (
                    body["reference"].strip(),
                    body["reason"].strip(),
                )
                if not body["reference"] or not body["reason"]:
                    raise BusinessError("INVALID_INPUT")
                try:
                    body["occurred_on"] = date.fromisoformat(body["occurred_on"])
                except ValueError:
                    raise BusinessError("INVALID_INPUT") from None
                entries = work.receivables.entries(actor, identifier)
                amount = body["amount"]
                if action in ("void", "invoice_cancel"):
                    original = next((r for r in entries if r["id"] == body["reverses_id"]), None)
                    allowed = ("receipt", "refund") if action == "void" else ("invoice",)
                    if (
                        original is None
                        or original["kind"] not in allowed
                        or any(r["reverses_id"] == body["reverses_id"] for r in entries)
                        or Decimal(original["amount"]) != amount
                    ):
                        raise BusinessError("RECEIVABLE_REVERSAL_INVALID", 409)
                    if original["kind"] == "receipt" and Decimal(
                        current["received"]
                    ) - amount < Decimal(current["refunded"]):
                        raise BusinessError("RECEIVABLE_REFUND_DEPENDENCY", 409)
                elif body["reverses_id"] is not None:
                    raise BusinessError("RECEIVABLE_REVERSAL_INVALID", 409)
                if action == "receipt" and amount > Decimal(current["remaining"]):
                    raise BusinessError("RECEIVABLE_OVERPAYMENT", 409)
                if action == "refund" and amount > Decimal(current["received"]) - Decimal(
                    current["refunded"]
                ):
                    raise BusinessError("RECEIVABLE_REFUND_EXCEEDED", 409)
                if action == "invoice" and amount > Decimal(current["amount"]) - Decimal(
                    current["invoiced"]
                ):
                    raise BusinessError("RECEIVABLE_INVOICE_EXCEEDED", 409)
                entry_id = work.receivables.add(actor, identifier, body)
            result = work.receivables.get(actor, identifier) | {
                "entries": work.receivables.entries(actor, identifier)
            }
            work.journal.audit(actor, command, entry_id)
            work.journal.finish(actor, command, key, result)
            return result
