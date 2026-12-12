"""Human-authorized statement recognition, reservations and fixed settlement versions."""

import base64
import binascii
import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from uuid import UUID

from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.statements.application.service import StatementService
from factoryflow.modules.statements.domain.draft import (
    calculate,
    canonical,
    period,
    reason,
    source_key,
)
from factoryflow.modules.statements.domain.lifecycle import confirmed_price, quantity, token
from factoryflow.modules.statements.domain.reply import propose


class StatementLifecycle:
    def __init__(self, transaction, read_transaction, store):
        self.transaction, self.read_transaction, self.store = transaction, read_transaction, store

    @staticmethod
    def lock(work, actor, identifier, expected=None, *, draft=False):
        initial = work.statements.get(actor, identifier, history=False)
        work.customers.lock(actor, UUID(initial["customer_id"]))
        work.lifecycle.lock_statement(actor, identifier)
        current = work.statements.get(actor, identifier, history=False)
        if expected is not None:
            StatementService.require_version(current, expected)
        if draft and current["status"] != "draft":
            raise BusinessError("STATEMENT_STATE_CONFLICT", 409)
        return current

    @staticmethod
    def touch(work, actor, current, action, why, *, review_adjustments=False):
        if review_adjustments:
            current["adjustments"] = [
                {**a, "status": "needs_review"} for a in current["adjustments"]
            ]
        work.statements.update(actor, current["id"], current, current["status"])
        work.statements.event(actor, current["id"], action, why)

    @staticmethod
    def finish(work, actor, key, action, identifier, result):
        work.journal.audit(actor, "statement." + action, identifier)
        work.journal.finish(actor, "statement." + action, key, result)
        return result

    def view(self, actor, identifier):
        with self.read_transaction() as work:
            work.statements.get(actor, identifier, history=False)
            return {
                kind: work.lifecycle.rows(actor, kind, statement=identifier)
                for kind in ("evidence", "approvals", "allocations", "reviews", "review_transfers")
            } | {"history": work.lifecycle.history(actor, identifier)}

    def listing(self, actor, kind, customer, cursor=None, limit=50):
        with self.read_transaction() as work:
            work.customers.require(actor, customer)
            return work.lifecycle.page(actor, kind, customer, cursor, limit)

    def trace_search(self, actor, customer, query=None, *, file_sha256=None):
        if file_sha256 is not None:
            if query is not None or not re.fullmatch(r"[a-f0-9]{64}", file_sha256):
                raise BusinessError("INVALID_INPUT")
            with self.read_transaction() as work:
                work.customers.require(actor, customer)
                return {
                    "items": work.lifecycle.trace_sources(actor, customer, file_sha256=file_sha256)
                }
        if not isinstance(query, str) or not query.strip() or len(query) > 300:
            raise BusinessError("INVALID_INPUT")
        query = query.strip()
        # Accept the existing Excel footer pasted with its descriptive label.
        identifiers = re.findall(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", query)
        with self.read_transaction() as work:
            work.customers.require(actor, customer)
            matches = work.lifecycle.trace_sources(actor, customer, query=query)
            if not matches and len(identifiers) == 1 and not query.startswith("FF:"):
                matches = work.lifecycle.trace_sources(
                    actor, customer, query=identifiers[0].lower()
                )
            return {"items": matches}

    def trace_source(self, actor, customer, delivery, line):
        with self.read_transaction() as work:
            work.customers.require(actor, customer)
            sources = work.lifecycle.trace_sources(actor, customer, delivery=delivery, line=line)
            if not sources:
                raise BusinessError("STATEMENT_TRACE_NOT_FOUND", 404)
            related = work.lifecycle.trace_related(actor, customer, delivery, line)
            records = {
                kind: [work.lifecycle.get(actor, kind, identifier) for identifier in related[kind]]
                for kind in ("approvals", "reviews", "allocations", "review_transfers")
            }
            statement_ids = {str(i) for i in related["statements"]}
            for values in records.values():
                statement_ids.update(row["statement_id"] for row in values)
            if len(statement_ids) > 100:
                raise BusinessError("STATEMENT_TRACE_TOO_LARGE", 409)
            statements = [
                work.statements.get(actor, identifier) for identifier in sorted(statement_ids)
            ]
            evidence = {}
            for identifier in statement_ids:
                for row in work.lifecycle.rows(actor, "evidence", statement=identifier):
                    evidence[row["id"]] = row
            for approval in records["approvals"]:
                for identifier in (
                    approval["sent_id"],
                    approval["feedback_id"],
                    (approval.get("correction") or {}).get("evidence_id"),
                ):
                    if identifier and identifier not in evidence:
                        row = work.lifecycle.get(actor, "evidence", identifier)
                        if row["customer_id"] != str(customer):
                            raise BusinessError("STATEMENT_SOURCE_INVALID", 409)
                        evidence[identifier] = row
            entity_ids = {r["id"] for values in records.values() for r in values}
            history = [
                h
                for identifier in sorted(statement_ids)
                for h in work.lifecycle.history(actor, identifier)
                if h["entity_id"] in entity_ids
            ]
            key = (str(delivery), str(line))
            returned = work.deliveries.returned(actor, [key]).get(key, Decimal(0))
            approvals = records["approvals"]
            approved = sum((Decimal(a["quantity"]) for a in approvals), Decimal(0))
            settled = sum((Decimal(a["settled_quantity"]) for a in approvals), Decimal(0))
            allocation_ids = {row["id"] for row in records["allocations"]}
            allocation_amounts = {}
            for statement in statements:
                for snapshot in [h["snapshot"] for h in statement["history"]] + [statement]:
                    lines = snapshot.get("settlement_lines", [])
                    offset = len(snapshot.get("lines", []))
                    amounts = snapshot.get("calculation", {}).get("line_amounts", [])
                    for index, row in enumerate(lines, offset):
                        # Keep the original statement index even when other sources share it.
                        if row["allocation_id"] not in allocation_ids:
                            continue
                        if index < len(amounts) and amounts[index] is not None:
                            allocation_amounts[row["allocation_id"]] = amounts[index]
            return {
                **sources[0],
                "statements": statements,
                "pending_quantity": canonical(approved - settled),
                "allocation_amounts": allocation_amounts,
                "lifecycle": {**records, "evidence": list(evidence.values()), "history": history},
                "returned_quantity": canonical(returned),
                "approved_quantity": canonical(approved),
                "settled_quantity": canonical(settled),
                "reserved_quantity": canonical(
                    sum((Decimal(a["reserved_quantity"]) for a in approvals), Decimal(0))
                ),
                "available_quantity": canonical(
                    sum((Decimal(a["available_quantity"]) for a in approvals), Decimal(0))
                ),
                "review_quantity": canonical(
                    sum((Decimal(r["remaining_quantity"]) for r in records["reviews"]), Decimal(0))
                ),
            }

    def evidence(self, actor, key, identifier, kind, body):
        actor.require_write()
        person = reason(body["person"], True)
        note = reason(body.get("note", ""), kind == "feedback" and not body.get("content_base64"))
        try:
            occurred = date.fromisoformat(body["occurred_on"])
        except ValueError:
            raise BusinessError("INVALID_INPUT") from None
        content = None
        if body.get("content_base64"):
            try:
                content = base64.b64decode(body["content_base64"], validate=True)
            except ValueError, binascii.Error:
                raise BusinessError("INVALID_INPUT") from None
            signatures = {
                "image/png": b"\x89PNG\r\n\x1a\n",
                "image/jpeg": b"\xff\xd8\xff",
                "application/pdf": b"%PDF-",
            }
            if body.get("media_type") not in signatures or not content.startswith(
                signatures[body["media_type"]]
            ):
                raise BusinessError("FILE_TYPE_UNSUPPORTED")
            if not 0 < len(content) <= 10 * 1024 * 1024:
                raise BusinessError("FILE_TOO_LARGE", 413)
            name = body.get("filename", "").strip()
            if not name or len(name) > 180 or any(ord(c) < 32 for c in name):
                raise BusinessError("INVALID_INPUT")
        elif body.get("filename") or body.get("media_type"):
            raise BusinessError("INVALID_INPUT")
        payload = {k: v for k, v in body.items() if k != "content_base64"}
        payload.update(
            id=str(identifier), sha256=hashlib.sha256(content).hexdigest() if content else None
        )
        with self.transaction() as work:
            prior = work.journal.claim(actor, "statement." + kind, key, payload)
            if prior is not None:
                return prior
            current = self.lock(work, actor, identifier, body.get("expected_version"))
            if kind == "sent":
                record = work.exports.get(actor, body["export_id"])
                if (
                    record["statement_id"] != str(identifier)
                    or not record["current"]
                    or record["status"] != "ready"
                ):
                    raise BusinessError("STATEMENT_EXPORT_STALE", 409)
            digest = None
            if content:
                digest = self.store.put(
                    json.dumps(
                        {
                            "format": "statement-feedback-v1",
                            "sha256": payload["sha256"],
                            "base64": body["content_base64"],
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                )
            result = work.lifecycle.add(
                actor,
                "evidence",
                {
                    "statement_id": identifier,
                    "customer_id": current["customer_id"],
                    "kind": kind,
                    "export_id": body.get("export_id"),
                    "statement_version": current["version"],
                    "person": person,
                    "occurred_on": occurred,
                    "note": note,
                    "object_hash": digest,
                    "media_type": body.get("media_type"),
                    "filename": body.get("filename"),
                },
            )
            return self.finish(work, actor, key, kind, identifier, result)

    def download_evidence(self, actor, identifier):
        with self.read_transaction() as work:
            row = work.lifecycle.get(actor, "evidence", identifier)
        if not row["object_hash"]:
            raise BusinessError("STATEMENT_EVIDENCE_FILE_MISSING", 404)
        envelope = json.loads(self.store.read(row["object_hash"]))
        content = base64.b64decode(envelope["base64"], validate=True)
        if hashlib.sha256(content).hexdigest() != envelope["sha256"]:
            raise BusinessError("EVIDENCE_INTEGRITY_FAILED", 503)
        return row, content

    @staticmethod
    def consume(work, actor, current, body):
        line = next(
            (
                x
                for x in current["lines"]
                if source_key(x) == source_key(body) and x["status"] == "included"
            ),
            None,
        )
        if line is None:
            raise BusinessError("STATEMENT_SOURCE_INVALID", 409)
        q = quantity(body["quantity"], line["source"])
        if q > Decimal(line["quantity"]):
            raise BusinessError("STATEMENT_QUANTITY_EXCEEDED", 409)
        original = {**line}
        line["quantity"] = canonical(Decimal(line["quantity"]) - q)
        line["status"] = "included" if Decimal(line["quantity"]) else "released"
        line["reason"] = body["reason"]
        work.statements.consume_line(actor, current["id"], line)
        return original, q

    def command(self, actor, key, identifier, action, body):
        actor.require_write()
        body = {**body, "reason": reason(body.get("reason"), True)}
        with self.transaction() as work:
            prior = work.journal.claim(
                actor, "statement." + action, key, {"id": str(identifier), **body}
            )
            if prior is not None:
                return prior
            current = self.lock(
                work,
                actor,
                identifier,
                body["expected_version"],
                draft=action != "correct_settlement",
            )
            if action == "apply_reply":
                result = self.apply_reply(work, actor, current, body)
            elif action == "approve":
                result = self.approve(work, actor, current, body)
            elif action == "review":
                result = self.review(work, actor, current, body)
            elif action == "claim_review":
                result = self.claim_review(work, actor, current, body)
            elif action == "reserve":
                result = self.reserve(work, actor, current, body)
            elif action == "release":
                result = self.release(work, actor, current, body)
            elif action == "settle":
                result = self.settle(work, actor, current, body)
            elif action == "correct_settlement":
                result = self.correct_settlement(work, actor, current, body)
            else:
                raise ValueError("unsupported statement command")
            if action in {"approve", "review", "reserve"}:
                self.touch(work, actor, current, action, body["reason"])
            return self.finish(work, actor, key, action, identifier, result)

    def reply_preview(
        self,
        actor,
        identifier,
        feedback_id,
        delivery_id=None,
        order_line_id=None,
        *,
        reply_text=None,
    ):
        with self.read_transaction() as work:
            current = work.statements.get(actor, identifier, history=False)
            return self.reply_plan(
                work, actor, current, feedback_id, delivery_id, order_line_id, reply_text=reply_text
            )

    @staticmethod
    def reply_plan(
        work, actor, current, feedback_id, delivery_id, order_line_id, *, reply_text=None
    ):
        # Only a registered reply may produce a token. Never invent missing evidence.
        rows = work.lifecycle.rows(actor, "evidence", statement=current["id"])
        if (reply_text is None) == (feedback_id is None):
            raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
        feedback = None
        if feedback_id is not None:
            if not rows or rows[-1]["id"] != str(feedback_id) or rows[-1]["kind"] != "feedback":
                raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
            feedback = rows[-1]
            reply_text = feedback["note"]
        history = rows[:-1] if feedback else rows
        if not history or history[-1]["kind"] != "sent":
            raise BusinessError("STATEMENT_REPLY_MANUAL", 409)
        sent = history[-1]
        exported = work.exports.get(actor, sent["export_id"])
        if (
            current["status"] != "draft"
            or current["adjustments"]
            or current["approval_refs"]
            or current["settlement_lines"]
            or current["calculation"]["total"] is None
            or any(
                r["status"] != "included"
                or r["source"].get("currency", "CNY") != current["currency"]
                for r in current["lines"]
            )
            or any(r["occurred_on"] > sent["occurred_on"] for r in history[:-1])
            or sent["statement_version"] != current["version"]
            or sent["customer_id"] != current["customer_id"]
            or (
                feedback
                and (
                    feedback["object_hash"]
                    or feedback["occurred_on"] < sent["occurred_on"]
                    or feedback["statement_version"] != current["version"]
                    or feedback["customer_id"] != current["customer_id"]
                )
            )
            or not exported["current"]
            or exported["status"] != "ready"
            or exported["snapshot"]["statement"] != current
            or work.lifecycle.rows(actor, "review_transfers", statement=current["id"])
        ):
            raise BusinessError("STATEMENT_REPLY_MANUAL", 409)
        proposal = propose(current, reply_text, delivery_id, order_line_id)
        total = current["calculation"]["total"]
        result = proposal | {
            "statement_id": current["id"],
            "expected_version": current["version"],
            "sent_id": sent["id"],
            "currency": current["currency"],
            "original_total": total,
            "total_difference": None,
        }
        if proposal["status"] == "ready":
            with localcontext() as context:
                context.prec = 64
                difference = Decimal(total) - Decimal(proposal["calculation"]["total"])
            result["total_difference"] = format(difference, ".2f")
        if feedback is None:
            return result
        result.update(feedback_id=feedback["id"], token=None)
        if proposal["status"] == "ready":
            result["token"] = token(
                {
                    "plan": result,
                    "evidence": [r["id"] for r in rows],
                    "export": sent["export_id"],
                    "reply": feedback["note"],
                }
            )
        return result

    def apply_reply(self, work, actor, current, body):
        if body["confirmed"] is not True:
            raise BusinessError("STATEMENT_REPLY_CONFIRMATION_REQUIRED", 409)
        plan = self.reply_plan(
            work,
            actor,
            current,
            body["feedback_id"],
            body.get("delivery_id"),
            body.get("order_line_id"),
        )
        if plan["token"] != body["preview_token"] or plan["status"] != "ready":
            raise BusinessError("STATEMENT_PREVIEW_STALE", 409)
        proof = {"feedback_id": plan["feedback_id"], "sent_id": plan["sent_id"], "lines": []}
        approvals = reviews = 0
        for row in plan["lines"]:
            source = {"delivery_id": row["delivery_id"], "order_line_id": row["order_line_id"]}
            receipt = source | {"quote": row["quote"]}
            if row["approved_quantity"] != "0":
                approval = self.record_approval(
                    work,
                    actor,
                    current,
                    source
                    | {
                        "quantity": row["approved_quantity"],
                        "unit_price": row["unit_price"],
                        "target_start": current["period_start"],
                        "target_end": current["period_end"],
                        "sent_id": plan["sent_id"],
                        "feedback_id": plan["feedback_id"],
                        "reason": body["reason"],
                    },
                )
                allocation = self.reserve(
                    work,
                    actor,
                    current,
                    {
                        "approval_id": approval["id"],
                        "approval_version": approval["version"],
                        "quantity": row["approved_quantity"],
                        "reason": body["reason"],
                    },
                )
                receipt.update(approval_id=approval["id"], allocation_id=allocation["id"])
                approvals += 1
            if row["review_quantity"] != "0":
                review = self.review(
                    work,
                    actor,
                    current,
                    source
                    | {
                        "quantity": row["review_quantity"],
                        "reason": row["quote"],
                    },
                )
                receipt["review_id"] = review["id"]
                reviews += 1
            proof["lines"].append(receipt)
        work.statements.update(actor, current["id"], current)
        work.statements.event(actor, current["id"], "apply_reply", body["reason"], reply=proof)
        return {
            "statement_id": current["id"],
            "version": current["version"] + 1,
            "approval_count": approvals,
            "review_count": reviews,
        }

    def approve(self, work, actor, current, body):
        sent = work.lifecycle.get(actor, "evidence", body["sent_id"])
        feedback = work.lifecycle.get(actor, "evidence", body["feedback_id"])
        if (
            any(e["statement_id"] != current["id"] for e in (sent, feedback))
            or sent["kind"] != "sent"
            or feedback["kind"] != "feedback"
        ):
            raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
        sent_record = work.exports.get(actor, sent["export_id"])
        original = sent_record["snapshot"]["statement"]
        sent_line = next(
            (
                x
                for x in original["lines"]
                if source_key(x) == source_key(body) and x["status"] == "included"
            ),
            None,
        )
        if sent_line is None or quantity(body["quantity"], sent_line["source"]) > Decimal(
            sent_line["quantity"]
        ):
            raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
        current_line = next(
            (
                x
                for x in current["lines"]
                if source_key(x) == source_key(body) and x["status"] == "included"
            ),
            None,
        )
        if current_line is None or current_line.get(
            "external_document_number", ""
        ) != sent_line.get("external_document_number", ""):
            raise BusinessError("STATEMENT_EXTERNAL_NUMBER_MISMATCH", 409)
        return self.record_approval(work, actor, current, body)

    def record_approval(self, work, actor, current, body):
        p = confirmed_price(body["unit_price"])
        start, end = period(body["target_start"], body["target_end"])
        source, q = self.consume(work, actor, current, body)
        if end < source["source"]["delivery_date"]:
            raise BusinessError("STATEMENT_PERIOD_INVALID")
        result = work.lifecycle.add(
            actor,
            "approvals",
            {
                "statement_id": current["id"],
                "customer_id": current["customer_id"],
                "delivery_id": source["delivery_id"],
                "order_line_id": source["order_line_id"],
                "external_document_number": source.get("external_document_number", ""),
                "sent_id": body["sent_id"],
                "feedback_id": body["feedback_id"],
                "quantity": q,
                "unit_price": p,
                "target_start": start,
                "target_end": end,
                "reason": body["reason"],
                "source": source["source"],
                "review_quantity": min(
                    q, work.lifecycle.review_claimed(actor, current["id"], source)
                ),
            },
        )
        work.lifecycle.approve_transfers(
            actor, current["id"], source, q, body["reason"], result["id"]
        )
        return result

    def review(self, work, actor, current, body):
        transfers = [
            x
            for x in work.lifecycle.rows(actor, "review_transfers", statement=current["id"])
            if x["status"] == "claimed"
            and source_key(work.lifecycle.get(actor, "reviews", x["review_id"])) == source_key(body)
        ]
        source, q = self.consume(work, actor, current, body)
        remaining = Decimal(source["quantity"]) - q
        freed = max(
            Decimal(0), sum((Decimal(x["quantity"]) for x in transfers), Decimal(0)) - remaining
        )
        work.lifecycle.reconcile_transfers(actor, current["id"], current["lines"], body["reason"])
        if q > freed:
            result = work.lifecycle.add(
                actor,
                "reviews",
                {
                    "statement_id": current["id"],
                    "customer_id": current["customer_id"],
                    "delivery_id": source["delivery_id"],
                    "order_line_id": source["order_line_id"],
                    "quantity": q - freed,
                    "reason": body["reason"],
                    "external_document_number": source.get("external_document_number", ""),
                    "source": source["source"],
                },
            )
        else:
            result = work.lifecycle.get(actor, "reviews", transfers[0]["review_id"])
        return result

    def claim_review(self, work, actor, current, body):
        review = work.lifecycle.get(actor, "reviews", body["review_id"])
        StatementService.require_version(review, body["review_version"])
        if review["source"].get("currency", "CNY") != current.get("currency", "CNY"):
            raise BusinessError("STATEMENT_CURRENCY_MISMATCH", 409)
        if (
            review["customer_id"] != current["customer_id"]
            or review["source"]["delivery_date"] > current["period_end"]
        ):
            raise BusinessError("STATEMENT_SOURCE_INVALID", 409)
        work.deliveries.lock_sources(actor, [source_key(review)])
        q = quantity(body["quantity"], review["source"])
        if q > Decimal(review["remaining_quantity"]):
            raise BusinessError("STATEMENT_QUANTITY_EXCEEDED", 409)
        p = canonical(confirmed_price(body["unit_price"]))
        existing = next((x for x in current["lines"] if source_key(x) == source_key(review)), None)
        if (
            existing
            and existing["status"] == "included"
            and existing.get("external_document_number", "")
            != review.get("external_document_number", "")
        ):
            raise BusinessError("STATEMENT_EXTERNAL_NUMBER_MISMATCH", 409)
        if existing and existing["status"] == "included":
            if existing["unit_price"] != p:
                raise BusinessError("STATEMENT_PRICE_CONFLICT", 409)
            existing["quantity"] = canonical(Decimal(existing["quantity"]) + q)
        else:
            line = {k: review[k] for k in ("delivery_id", "order_line_id", "source")}
            line["external_document_number"] = review.get("external_document_number", "")
            line.update(
                quantity=canonical(q), unit_price=p, status="included", reason=body["reason"]
            )
            if existing:
                current["lines"].remove(existing)
            current["lines"].append(line)
        work.statements.write_lines(actor, current["id"], current["customer_id"], current["lines"])
        work.lifecycle.add(
            actor,
            "review_transfers",
            {
                "statement_id": current["id"],
                "customer_id": current["customer_id"],
                "review_id": review["id"],
                "quantity": q,
                "status": "claimed",
                "reason": body["reason"],
            },
        )
        self.touch(work, actor, current, "claim_review", body["reason"])
        return work.statements.get(actor, current["id"])

    def reserve(self, work, actor, current, body):
        approval = work.lifecycle.get(actor, "approvals", body["approval_id"])
        StatementService.require_version(approval, body["approval_version"])
        if approval["source"].get("currency", "CNY") != current.get("currency", "CNY"):
            raise BusinessError("STATEMENT_CURRENCY_MISMATCH", 409)
        if approval["customer_id"] != current["customer_id"] or (
            approval["target_start"],
            approval["target_end"],
        ) != (current["period_start"], current["period_end"]):
            raise BusinessError("STATEMENT_TARGET_MISMATCH", 409)
        q = quantity(body["quantity"], approval["source"])
        if q > Decimal(approval["available_quantity"]):
            raise BusinessError("STATEMENT_QUANTITY_EXCEEDED", 409)
        result = work.lifecycle.add(
            actor,
            "allocations",
            {
                "statement_id": current["id"],
                "customer_id": current["customer_id"],
                "approval_id": approval["id"],
                "quantity": q,
                "unit_price": Decimal(approval["unit_price"]),
                "status": "reserved",
                "reason": body["reason"],
            },
        )
        return result

    def release(self, work, actor, current, body):
        row = work.lifecycle.get(actor, "allocations", body["allocation_id"])
        StatementService.require_version(row, body["allocation_version"])
        if row["statement_id"] != current["id"] or row["status"] != "reserved":
            raise BusinessError("STATEMENT_STATE_CONFLICT", 409)
        result = work.lifecycle.change(
            actor, "allocations", row["id"], {"status": "released", "reason": body["reason"]}
        )
        self.touch(work, actor, current, "release", body["reason"], review_adjustments=True)
        return result

    @staticmethod
    def settlement_preview(work, actor, current, body):
        blockers = []
        if current["status"] != "draft":
            blockers.append("STATEMENT_STATE_CONFLICT")
        if any(x["status"] == "included" for x in current["lines"]):
            blockers.append("STATEMENT_UNAPPROVED_QUANTITY")
        if not body["fees_confirmed"]:
            blockers.append("STATEMENT_FEES_UNKNOWN")
        if body["reconfirmation"] == "unknown":
            blockers.append("STATEMENT_RECONFIRMATION_UNKNOWN")
        evidence = work.lifecycle.rows(actor, "evidence", statement=current["id"])
        selected = body.get("reconfirmation_evidence_id")
        if body["reconfirmation"] == "received":
            # Existing manual clients can still attest to their feedback set.
            # A reply batch needs a separate signature for the resulting version.
            choices = {
                e["id"]
                for e in evidence
                if e["kind"] == "feedback" and e["statement_version"] == current["version"]
            }
            if (
                not choices
                or (selected is not None and str(selected) not in choices)
                or (selected is None and work.statements.has_reply_batch(actor, current["id"]))
            ):
                blockers.append("STATEMENT_RECONFIRMATION_EVIDENCE_REQUIRED")
        elif selected is not None:
            blockers.append("STATEMENT_EVIDENCE_MISMATCH")
        if any(x["status"] == "needs_review" for x in current["adjustments"]):
            blockers.append("STATEMENT_ADJUSTMENTS_REVIEW")
        total = current["calculation"]["total"]
        if total is None or Decimal(total) < 0:
            blockers.append("STATEMENT_AMOUNT_UNCONFIRMED")
        allocations = work.lifecycle.rows(actor, "allocations", statement=current["id"])
        approvals = work.lifecycle.rows(actor, "approvals", statement=current["id"])
        # An explicit transfer of all approvals to a different period may close at zero.
        # Cancelling all current selections alone does not authorize an empty settlement.
        carried = approvals and all(
            (a["target_start"], a["target_end"]) != (current["period_start"], current["period_end"])
            for a in approvals
        )
        if not any(x["status"] == "reserved" for x in allocations) and not carried:
            blockers.append("STATEMENT_EMPTY_SETTLEMENT")
        inputs = {k: v for k, v in body.items() if k != "preview_token"}
        return {
            "token": token(
                {
                    "statement": current,
                    "allocations": allocations,
                    "approvals": approvals,
                    "evidence": [row["id"] for row in evidence],
                    "input": inputs,
                }
            ),
            "blockers": blockers,
            "calculation": current["calculation"],
            "affected_allocations": [x for x in allocations if x["status"] == "reserved"],
        }

    def preview(self, actor, identifier, body):
        body = {**body, "reason": reason(body["reason"], True)}
        with self.read_transaction() as work:
            current = work.statements.get(actor, identifier, history=False)
            StatementService.require_version(current, body["expected_version"])
            return self.settlement_preview(work, actor, current, body)

    def settle(self, work, actor, current, body):
        preview = self.settlement_preview(work, actor, current, body)
        if preview["blockers"]:
            raise BusinessError(preview["blockers"][0], 409)
        if preview["token"] != body["preview_token"]:
            raise BusinessError("STATEMENT_PREVIEW_STALE", 409)
        for row in preview["affected_allocations"]:
            work.lifecycle.change(
                actor,
                "allocations",
                row["id"],
                {
                    "status": "settled",
                    "settlement_version": current["version"] + 1,
                    "reason": body["reason"],
                },
            )
        work.lifecycle.confirmed_header(
            actor, current["id"], body["fees_confirmed"], body["reconfirmation"]
        )
        work.statements.event(
            actor,
            current["id"],
            "settle",
            body["reason"],
            reconfirmation_evidence_id=body.get("reconfirmation_evidence_id"),
        )
        return work.statements.get(actor, current["id"])

    @staticmethod
    def approval_impact(work, actor, approval, body):
        rows = work.lifecycle.rows(actor, "allocations", approval=approval["id"])
        affected = [r for r in rows if r["status"] == "reserved"]
        inputs = {k: v for k, v in body.items() if k != "preview_token"}
        return {
            "token": token({"approval": approval, "allocations": rows, "input": inputs}),
            "affected_allocations": affected,
            "blockers": [],
            "calculation": None,
        }

    def change_approval(self, actor, key, identifier, action, body, *, preview=False):
        if not preview:
            actor.require_write()
        body = {**body, "reason": reason(body["reason"], True)}
        with self.read_transaction() if preview else self.transaction() as work:
            if not preview:
                prior = work.journal.claim(
                    actor, "statement." + action, key, {"id": str(identifier), **body}
                )
                if prior is not None:
                    return prior
            approval = work.lifecycle.get(actor, "approvals", identifier)
            if not preview:
                work.customers.lock(actor, UUID(approval["customer_id"]))
                approval = work.lifecycle.get(actor, "approvals", identifier)
            StatementService.require_version(approval, body["expected_version"])
            impact = self.approval_impact(work, actor, approval, body)
            settled = Decimal(approval["settled_quantity"])
            changes = {"reason": body["reason"]}
            if action == "defer":
                start, end = period(body["target_start"], body["target_end"])
                if (
                    end < approval["source"]["delivery_date"]
                    or Decimal(approval["quantity"]) == settled
                ):
                    impact["blockers"].append("STATEMENT_NO_PENDING_QUANTITY")
                changes.update(target_start=start, target_end=end)
            else:
                q = quantity(body["quantity"], approval["source"], allow_zero=True)
                p = confirmed_price(body["unit_price"])
                if settled:
                    impact["blockers"].append("STATEMENT_FORMAL_CORRECTION_REQUIRED")
                if q > Decimal(approval["quantity"]):
                    impact["blockers"].append("STATEMENT_REAPPROVAL_REQUIRED")
                if body["disposition"] != "review":
                    impact["blockers"].append("STATEMENT_DISPOSITION_REQUIRED")
                evidence = work.lifecycle.get(actor, "evidence", body["evidence_id"])
                if (
                    evidence["customer_id"] != approval["customer_id"]
                    or evidence["kind"] != "feedback"
                ):
                    impact["blockers"].append("STATEMENT_EVIDENCE_MISMATCH")
                changes.update(quantity=q, unit_price=p)
            if preview:
                return impact
            if impact["blockers"]:
                raise BusinessError(impact["blockers"][0], 409)
            if body["preview_token"] != impact["token"]:
                raise BusinessError("STATEMENT_PREVIEW_STALE", 409)
            self.cancel_reservations(work, actor, impact["affected_allocations"], body["reason"])
            if action == "correct_approval":
                changes["correction"] = self.correction_record(actor, approval, body)
            result = work.lifecycle.change(actor, "approvals", identifier, changes)
            if action == "correct_approval" and Decimal(approval["quantity"]) > changes["quantity"]:
                self.add_review(
                    work,
                    actor,
                    approval,
                    Decimal(approval["quantity"]) - changes["quantity"],
                    body["reason"],
                )
            return self.finish(work, actor, key, action, identifier, result)

    @staticmethod
    def add_review(work, actor, approval, q, why):
        return work.lifecycle.add(
            actor,
            "reviews",
            {
                k: approval[k]
                for k in ("statement_id", "customer_id", "delivery_id", "order_line_id", "source")
            }
            | {
                "quantity": q,
                "reason": why,
                "external_document_number": approval.get("external_document_number", ""),
            },
        )

    def cancel_reservations(self, work, actor, rows, why):
        touched = set()
        for row in rows:
            work.lifecycle.change(
                actor, "allocations", row["id"], {"status": "released", "reason": why}
            )
            touched.add(row["statement_id"])
        for identifier in sorted(touched):
            current = self.lock(work, actor, identifier, draft=True)
            self.touch(work, actor, current, "cancel_reservations", why, review_adjustments=True)

    def correction_preview(self, actor, identifier, body):
        body = {**body, "reason": reason(body["reason"], True)}
        with self.read_transaction() as work:
            current = work.statements.get(actor, identifier, history=False)
            StatementService.require_version(current, body["expected_version"])
            return self.formal_impact(work, actor, current, body)[0]

    def formal_impact(self, work, actor, current, body):
        row = work.lifecycle.get(actor, "allocations", body["allocation_id"])
        approval = work.lifecycle.get(actor, "approvals", row["approval_id"])
        evidence = work.lifecycle.get(actor, "evidence", body["evidence_id"])
        rows = work.lifecycle.rows(actor, "allocations", approval=approval["id"])
        q = quantity(body["quantity"], approval["source"], allow_zero=True)
        p = confirmed_price(body["unit_price"])
        blockers = []
        if (
            current["status"] != "confirmed"
            or row["statement_id"] != current["id"]
            or row["status"] != "settled"
        ):
            blockers.append("STATEMENT_STATE_CONFLICT")
        if evidence["customer_id"] != current["customer_id"] or evidence["kind"] != "feedback":
            blockers.append("STATEMENT_EVIDENCE_MISMATCH")
        if (
            body["cause"] not in ("entry_error", "customer_change")
            or not body["no_downstream_effects"]
        ):
            blockers.append("STATEMENT_DOWNSTREAM_EFFECTS")
        if (work.receivables is not None and work.receivables.downstream(actor, current["id"])) or (
            work.deliveries.returned(actor, [source_key(approval)]).get(source_key(approval))
        ):
            blockers.append("STATEMENT_DOWNSTREAM_EFFECTS")
        # A later formal use of this approval requires a separately designed reversal.
        if any(x["status"] == "settled" and x["id"] != row["id"] for x in rows):
            blockers.append("STATEMENT_DOWNSTREAM_EFFECTS")
        if q > Decimal(row["quantity"]):
            blockers.append("STATEMENT_REAPPROVAL_REQUIRED")
        if any(
            x.get("delivery_id") == approval["delivery_id"]
            and x.get("order_line_id") == approval["order_line_id"]
            for x in current["adjustments"]
        ):
            blockers.append("STATEMENT_RELATED_FEES_REVIEW")
        affected = [x for x in rows if x["status"] == "reserved"]
        inputs = {k: v for k, v in body.items() if k != "preview_token"}
        revised_lines = [
            {**line, "quantity": canonical(q), "unit_price": canonical(p)}
            if line["allocation_id"] == row["id"]
            else line
            for line in current["settlement_lines"]
        ]
        calculation = calculate(
            current["lines"] + revised_lines,
            current["tax_mode"],
            current["tax_rate"],
            current["adjustments"],
        )
        if calculation["total"] is None or Decimal(calculation["total"]) < 0:
            blockers.append("STATEMENT_AMOUNT_UNCONFIRMED")
        preview = {
            "token": token(
                {"statement": current, "approval": approval, "rows": rows, "input": inputs}
            ),
            "blockers": blockers,
            "affected_allocations": affected,
            "calculation": calculation,
        }
        return preview, row, approval, q, p

    def correct_settlement(self, work, actor, current, body):
        preview, row, approval, q, p = self.formal_impact(work, actor, current, body)
        if preview["blockers"]:
            raise BusinessError(preview["blockers"][0], 409)
        if preview["token"] != body["preview_token"]:
            raise BusinessError("STATEMENT_PREVIEW_STALE", 409)
        self.cancel_reservations(work, actor, preview["affected_allocations"], body["reason"])
        version = current["version"] + 1
        work.lifecycle.change(
            actor,
            "allocations",
            row["id"],
            {"status": "superseded", "superseded_version": version, "reason": body["reason"]},
        )
        difference = Decimal(row["quantity"]) - q
        correction = self.correction_record(actor, row, body)
        changes = {"unit_price": p, "reason": body["reason"], "correction": correction}
        if body["disposition"] == "review":
            changes["quantity"] = Decimal(approval["quantity"]) - difference
        work.lifecycle.change(actor, "approvals", approval["id"], changes)
        if difference and body["disposition"] == "review":
            self.add_review(work, actor, approval, difference, body["reason"])
        if q:
            work.lifecycle.add(
                actor,
                "allocations",
                {
                    "statement_id": current["id"],
                    "customer_id": current["customer_id"],
                    "approval_id": approval["id"],
                    "quantity": q,
                    "unit_price": p,
                    "status": "settled",
                    "settlement_version": version,
                    "reason": body["reason"],
                },
            )
        work.statements.update(actor, current["id"], current, "confirmed")
        work.statements.event(
            actor, current["id"], "correct_settlement", body["reason"], correction=correction
        )
        return work.statements.get(actor, current["id"])

    @staticmethod
    def correction_record(actor, original, body):
        return {
            "evidence_id": body["evidence_id"],
            "cause": body["cause"],
            "disposition": body["disposition"],
            "previous_quantity": original["quantity"],
            "quantity": canonical(quantity(body["quantity"], allow_zero=True)),
            "previous_unit_price": original["unit_price"],
            "unit_price": canonical(confirmed_price(body["unit_price"])),
            "reason": body["reason"],
            "actor_id": str(actor.user_id),
            "recorded_at": datetime.now(UTC).isoformat(),
            "no_downstream_effects": body.get("no_downstream_effects", True),
        }
