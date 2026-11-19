"""Strict transport contracts for optional read-only statement assistance."""

from typing import Annotated, Literal
from uuid import UUID

from factoryflow.modules.statements.adapters.http import (
    CurrentActor,
    StatementSource,
)
from factoryflow.platform.http import ERROR_RESPONSES, StrictDTO, services
from fastapi import APIRouter, Query, Request
from pydantic import Field

router = APIRouter(tags=["Statement assistance"], responses=ERROR_RESPONSES)


class CheckFeedback(StrictDTO):
    id: UUID
    statement_id: UUID
    statement_version: int
    occurred_on: str
    note: str
    has_attachment: bool
    has_text: bool


class CheckFeedbackPage(StrictDTO):
    kind: Literal["feedback_choices"]
    statement_id: UUID
    statement_version: int
    items: list[CheckFeedback]
    next_cursor: UUID | None
    complete: bool


class CheckStatement(StrictDTO):
    id: UUID
    customer_id: UUID
    customer_name: str
    period_start: str
    period_end: str
    currency: Literal["CNY", "USD"]
    status: Literal["draft", "confirmed", "void", "abandoned"]
    version: int


class CheckApproval(StrictDTO):
    id: UUID
    statement_id: UUID
    quantity: str
    version: int
    unit_price: str
    target_start: str
    target_end: str
    reserved_quantity: str
    settled_quantity: str
    available_quantity: str
    sent_id: UUID
    feedback_id: UUID


class CheckReview(StrictDTO):
    id: UUID
    statement_id: UUID
    quantity: str
    version: int
    remaining_quantity: str


class CheckAllocation(StrictDTO):
    id: UUID
    statement_id: UUID
    approval_id: UUID
    quantity: str
    unit_price: str
    status: Literal["reserved", "settled"]
    version: int


class CheckTransfer(StrictDTO):
    id: UUID
    statement_id: UUID
    review_id: UUID
    approval_id: UUID | None
    quantity: str
    status: Literal["claimed", "approved"]
    version: int


class CheckLine(StrictDTO):
    source_ref: str
    source: StatementSource
    draft_quantity: str
    unit_price: str | None
    status: Literal["included", "deferred", "source_void", "released"]
    external_document_number: str
    approvals: list[CheckApproval]
    reviews: list[CheckReview]
    allocations: list[CheckAllocation]
    transfers: list[CheckTransfer]
    can_review: bool


class CheckCalculation(StrictDTO):
    priced_subtotal: str
    tax_base: str | None
    tax_amount: str | None
    total: str | None
    warnings: list[str]


class StatementCheckContext(StrictDTO):
    kind: Literal["context"]
    schema_version: Literal["statement-check-context-v1"]
    statement: CheckStatement
    feedback: CheckFeedback
    feedback_current: bool
    lines: list[CheckLine]
    calculation: CheckCalculation
    limitations: list[str]
    context_digest: str
    read_at: str


class StatementCheckInput(StrictDTO):
    feedback_id: UUID
    context_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class StatementCheckFinding(StrictDTO):
    source_ref: str | None
    kind: Literal[
        "quantity_difference", "next_period", "unit_mismatch", "needs_confirmation", "no_issue"
    ]
    quote: str
    reported_quantity: str | None
    reported_unit: str | None
    quantity_scope: Literal["this_delivery", "cumulative", "unknown"]
    reason: str
    question: str
    comparison_quantity: str | None
    difference: str | None
    validation: Literal["supported", "needs_confirmation"]
    can_review: bool


class StatementCheckUsage(StrictDTO):
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None


class StatementCheckResult(StrictDTO):
    status: Literal["ready", "stale"]
    statement_id: UUID
    feedback_id: UUID
    context_digest: str
    findings: list[StatementCheckFinding]
    uncovered_source_refs: list[str]
    provider: str
    requested_model: str
    response_model: str
    elapsed_ms: int
    usage: StatementCheckUsage
    run_id: UUID
    limitations: list[str]


@router.get(
    "/statements/{statement_id}/check-context",
    operation_id="getStatementCheckContext",
    response_model=CheckFeedbackPage | StatementCheckContext,
)
def check_context(
    statement_id: UUID,
    request: Request,
    actor: CurrentActor,
    feedback_id: UUID | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return services(request).statement_checks.context(
        actor, statement_id, feedback_id, cursor, limit
    )


@router.post(
    "/statements/{statement_id}/ai-check",
    operation_id="checkStatementReply",
    response_model=StatementCheckResult,
)
def check_reply(
    statement_id: UUID, body: StatementCheckInput, request: Request, actor: CurrentActor
):
    return services(request).statement_checks.analyze(
        actor, statement_id, body.feedback_id, body.context_digest
    )
