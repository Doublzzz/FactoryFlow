"""Read-only statement checks; all external analysis follows a closed read snapshot."""

from datetime import UTC, datetime
from uuid import uuid4

from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.statements.domain.checks import (
    MAX_LINES,
    context_snapshot,
    feedback_choice,
    validate_findings,
)
from factoryflow.modules.statements.domain.draft import source_key


class StatementChecks:
    def __init__(self, read_transaction, provider=None, evidence=None):
        self.read_transaction = read_transaction
        self.provider = provider
        self.evidence = evidence

    def context(self, actor, statement_id, feedback_id=None, cursor=None, limit=50):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise BusinessError("INVALID_INPUT")
        if feedback_id is not None and cursor is not None:
            raise BusinessError("INVALID_INPUT")
        with self.read_transaction() as work:
            statement = work.statements.get(actor, statement_id, history=False)
            if feedback_id is None:
                page = work.lifecycle.check_feedback_page(actor, statement_id, cursor, limit)
                return {
                    "kind": "feedback_choices",
                    "statement_id": statement["id"],
                    "statement_version": statement["version"],
                    "items": [feedback_choice(row) for row in page["items"]],
                    "next_cursor": page["next_cursor"],
                    "complete": page["next_cursor"] is None,
                }
            feedback = work.lifecycle.get(actor, "evidence", feedback_id)
            if (
                feedback["kind"] != "feedback"
                or feedback["statement_id"] != statement["id"]
                or feedback["customer_id"] != statement["customer_id"]
            ):
                raise BusinessError("STATEMENT_EVIDENCE_MISMATCH", 409)
            ordinary = statement["lines"]
            settled = statement.get("settlement_lines", [])
            if len(ordinary) > MAX_LINES or len(settled) > MAX_LINES:
                raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
            keys = {source_key(row) for row in ordinary + settled}
            if len(keys) > MAX_LINES:
                raise BusinessError("STATEMENT_CHECK_TOO_LARGE")
            related = work.lifecycle.check_related(actor, statement["customer_id"], sorted(keys))
            result = context_snapshot(statement, feedback, related)
        return result | {"read_at": datetime.now(UTC).isoformat()}

    def analyze(self, actor, statement_id, feedback_id, context_digest):
        actor.require_write()
        context = self.context(actor, statement_id, feedback_id)
        if context["context_digest"] != context_digest:
            raise BusinessError("STATEMENT_CHECK_STALE", 409)
        if not context["feedback"]["has_text"]:
            raise BusinessError("STATEMENT_CHECK_TEXT_REQUIRED")
        if self.provider is None:
            raise BusinessError("STATEMENT_AI_NOT_CONFIGURED", 503)
        run_id = str(uuid4())
        record = {
            "schema_version": "statement-ai-run-v1",
            "run_id": run_id,
            "recorded_at": datetime.now(UTC).isoformat(),
            "context": context,
        }
        try:
            reply = self.provider(context)
        except BusinessError as error:
            if self.evidence:
                self.evidence(record | {"outcome": "provider_error", "error_code": str(error)})
            raise
        record.update(
            raw_content=reply["content"],
            model={k: v for k, v in reply.items() if k != "content"},
        )
        try:
            findings, uncovered = validate_findings(context, reply["content"])
        except BusinessError:
            if self.evidence:
                self.evidence(record | {"outcome": "invalid_response"})
            raise
        current = self.context(actor, statement_id, feedback_id)
        stale = current["context_digest"] != context_digest
        if stale:
            findings = [row | {"can_review": False} for row in findings]
        result = {
            "status": "stale" if stale else "ready",
            "statement_id": str(statement_id),
            "feedback_id": str(feedback_id),
            "context_digest": context_digest,
            "findings": findings,
            "uncovered_source_refs": uncovered,
            "provider": "deepseek",
            "requested_model": reply["requested_model"],
            "response_model": reply["response_model"],
            "elapsed_ms": reply["elapsed_ms"],
            "usage": reply["usage"],
            "run_id": run_id,
            "limitations": context["limitations"],
        }
        if self.evidence:
            self.evidence(record | {"outcome": result["status"], "result": result})
        return result
