"""Typed, whitelisted statement facts. This adapter never imports the owning server."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, TypeAdapter, model_validator

from factoryflow_mcp.order_projection import Projection, QuantityPolicy

Exact = Annotated[str, Field(pattern=r"^-?\d+(?:\.\d+)?$", max_length=128)]


def nonnegative(value):
    if Decimal(value) < 0:
        raise ValueError("Negative quantity or price")
    return value


PositiveOrZero = Annotated[Exact, AfterValidator(nonnegative)]


class Feedback(Projection):
    id: UUID
    statement_id: UUID
    statement_version: int = Field(ge=1)
    occurred_on: str
    note: str = Field(max_length=500)
    has_attachment: bool
    has_text: bool


class FeedbackPage(Projection):
    kind: Literal["feedback_choices"]
    statement_id: UUID
    statement_version: int = Field(ge=1)
    items: list[Feedback] = Field(max_length=100)
    next_cursor: UUID | None
    complete: bool

    @model_validator(mode="after")
    def consistent(self):
        if self.complete != (self.next_cursor is None) or any(
            row.statement_id != self.statement_id for row in self.items
        ):
            raise ValueError("Mismatched feedback page")
        return self


class Statement(Projection):
    id: UUID
    customer_id: UUID
    customer_name: str
    period_start: str
    period_end: str
    currency: Literal["CNY", "USD"]
    status: Literal["draft", "confirmed", "void", "abandoned"]
    version: int = Field(ge=1)


class Source(Projection):
    delivery_id: UUID
    order_line_id: UUID
    order_id: UUID
    revision_id: UUID
    customer_id: UUID
    delivery_date: str
    order_number: str | None
    line_number: int = Field(ge=1)
    description: str
    item_code: str | None
    item_name: str | None
    specification: str | None
    quantity: PositiveOrZero
    source_unit: str | None
    canonical_unit: str | None
    quantity_policy: QuantityPolicy
    source_unit_price: PositiveOrZero | None
    source_amount: PositiveOrZero | None
    currency: Literal["CNY", "USD"]


class Approval(Projection):
    id: UUID
    statement_id: UUID
    quantity: PositiveOrZero
    version: int = Field(ge=1)
    unit_price: PositiveOrZero
    target_start: str
    target_end: str
    reserved_quantity: PositiveOrZero
    settled_quantity: PositiveOrZero
    available_quantity: PositiveOrZero
    sent_id: UUID
    feedback_id: UUID


class Review(Projection):
    id: UUID
    statement_id: UUID
    quantity: PositiveOrZero
    version: int = Field(ge=1)
    remaining_quantity: PositiveOrZero


class Allocation(Projection):
    id: UUID
    statement_id: UUID
    approval_id: UUID
    quantity: PositiveOrZero
    unit_price: PositiveOrZero
    status: Literal["reserved", "settled"]
    version: int = Field(ge=1)


class Transfer(Projection):
    id: UUID
    statement_id: UUID
    review_id: UUID
    approval_id: UUID | None
    quantity: PositiveOrZero
    status: Literal["claimed", "approved"]
    version: int = Field(ge=1)


class Line(Projection):
    source_ref: str
    source: Source
    draft_quantity: PositiveOrZero
    unit_price: PositiveOrZero | None
    status: Literal["included", "deferred", "source_void", "released"]
    external_document_number: str
    approvals: list[Approval]
    reviews: list[Review]
    allocations: list[Allocation]
    transfers: list[Transfer]
    can_review: bool

    @model_validator(mode="after")
    def consistent(self):
        if (
            self.source_ref != f"{self.source.delivery_id}/{self.source.order_line_id}"
            or self.source.canonical_unit != self.source.quantity_policy.canonical_unit
        ):
            raise ValueError("Mismatched source reference")
        return self


class Calculation(Projection):
    priced_subtotal: Exact
    tax_base: Exact | None
    tax_amount: Exact | None
    total: Exact | None
    warnings: list[str]


class Context(Projection):
    kind: Literal["context"]
    schema_version: Literal["statement-check-context-v1"]
    statement: Statement
    feedback: Feedback
    feedback_current: bool
    lines: list[Line] = Field(max_length=100)
    calculation: Calculation
    limitations: list[str]
    context_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    read_at: str

    @model_validator(mode="after")
    def consistent(self):
        if (
            self.feedback.statement_id != self.statement.id
            or self.feedback_current != (self.feedback.statement_version == self.statement.version)
            or len({row.source_ref for row in self.lines}) != len(self.lines)
            or any(
                row.source.customer_id != self.statement.customer_id
                or row.source.currency != self.statement.currency
                for row in self.lines
            )
        ):
            raise ValueError("Mismatched statement context")
        return self


CHECK_RESPONSE = TypeAdapter(Annotated[FeedbackPage | Context, Field(discriminator="kind")])
