"""Typed transport for statement finance; no business inference."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from factoryflow.kernel.contracts import Actor
from factoryflow.platform.http import ERROR_RESPONSES, StrictDTO, require_actor, services
from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import Field, computed_field

router = APIRouter(tags=["Receivables"], responses=ERROR_RESPONSES)
CurrentActor = Annotated[Actor, Depends(require_actor)]
CommandKey = Annotated[UUID, Header(alias="Idempotency-Key")]


class ReceivableTotals(StrictDTO):
    amount: str
    received: str
    refunded: str
    invoiced: str
    remaining: str

    @computed_field
    @property
    def net_received(self) -> str:
        return format(Decimal(self.received) - Decimal(self.refunded), "f")


class ReceivableSummary(ReceivableTotals):
    statement_id: UUID
    customer_id: UUID
    customer_name: str
    period_start: str
    period_end: str
    settlement_version: int
    currency: Literal["CNY", "USD"]
    overdue: bool | None
    due_on: str | None
    terms: str | None
    terms_actor_id: UUID | None
    terms_recorded_at: str | None


class ReceivableEntry(StrictDTO):
    id: UUID
    statement_id: UUID
    customer_id: UUID
    kind: Literal["receipt", "refund", "invoice", "void", "invoice_cancel"]
    amount: str
    occurred_on: str
    reference: str
    reason: str
    reverses_id: UUID | None
    actor_id: UUID
    created_at: str


class ReceivableDetail(ReceivableSummary):
    entries: list[ReceivableEntry]


class ReceivablePage(StrictDTO):
    items: list[ReceivableSummary]
    totals: ReceivableTotals
    currency: Literal["CNY", "USD"]
    next_cursor: UUID | None


class OpenReceivable(StrictDTO):
    statement_id: UUID
    customer_id: UUID
    customer_name: str
    period_start: str
    period_end: str
    currency: Literal["CNY", "USD"]
    due_on: str | None
    remaining: str


class OpenReceivablePage(StrictDTO):
    items: list[OpenReceivable]
    next_cursor: UUID | None


class PaymentTermsInput(StrictDTO):
    customer_id: UUID
    due_on: str | None = Field(default=None, min_length=10, max_length=10)
    terms: str = Field(min_length=1, max_length=500)


class ReceivableEntryInput(StrictDTO):
    customer_id: UUID
    amount: str = Field(min_length=1, max_length=32)
    occurred_on: str = Field(min_length=10, max_length=10)
    reference: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=500)
    reverses_id: UUID | None = None


@router.get("/api/v1/receivables", response_model=ReceivablePage)
def listing(
    request: Request,
    actor: CurrentActor,
    customer_id: UUID,
    currency: Literal["CNY", "USD"] = "CNY",
    cursor: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
):
    return services(request).receivables.listing(actor, customer_id, currency, cursor, limit)


@router.get(
    "/api/v1/receivables/open",
    operation_id="listOpenReceivables",
    response_model=OpenReceivablePage,
)
def open_receivables(
    request: Request,
    actor: CurrentActor,
    cursor: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
):
    return services(request).receivables.open_balances(actor, cursor, limit)


@router.get("/api/v1/receivables/{statement_id}", response_model=ReceivableDetail)
def detail(request: Request, actor: CurrentActor, statement_id: UUID):
    return services(request).receivables.detail(actor, statement_id)


@router.post("/api/v1/receivables/{statement_id}/terms", response_model=ReceivableDetail)
def terms(
    request: Request,
    actor: CurrentActor,
    key: CommandKey,
    statement_id: UUID,
    body: PaymentTermsInput,
):
    return services(request).receivables.command(
        actor, key, statement_id, "terms", body.model_dump(mode="json")
    )


@router.post("/api/v1/receivables/{statement_id}/entries/{action}", response_model=ReceivableDetail)
def entry(
    request: Request,
    actor: CurrentActor,
    key: CommandKey,
    statement_id: UUID,
    action: Literal["receipt", "refund", "invoice", "void", "invoice_cancel"],
    body: ReceivableEntryInput,
):
    return services(request).receivables.command(
        actor, key, statement_id, action, body.model_dump(mode="json")
    )
