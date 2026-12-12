from typing import Annotated, Literal
from uuid import UUID

from factoryflow.kernel.contracts import Actor
from factoryflow.modules.fulfillment.adapters.layout_http import print_response
from factoryflow.modules.fulfillment.adapters.print_renderer import render_delivery
from factoryflow.platform.http import ERROR_RESPONSES, StrictDTO, require_actor, services
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field

router = APIRouter(tags=["Deliveries"], responses=ERROR_RESPONSES)
CurrentActor = Annotated[Actor, Depends(require_actor)]
CommandKey = Annotated[UUID, Header(alias="Idempotency-Key")]


class DeliveryLineInput(StrictDTO):
    order_line_id: UUID
    quantity: str = Field(min_length=1, max_length=64)


class DeliverySourceInput(StrictDTO):
    order_id: UUID
    revision_id: UUID
    expected_version: int = Field(ge=1, strict=True)
    lines: list[DeliveryLineInput] = Field(min_length=1, max_length=200)


class DeliveryInput(DeliverySourceInput):
    customer_id: UUID
    delivery_date: str = Field(min_length=10, max_length=10)
    additional_orders: list[DeliverySourceInput] = Field(default_factory=list, max_length=199)
    inventory_mode: Literal["sync", "skip"] = "sync"
    confirm_inventory_shortage: bool = Field(default=False, strict=True)


class ReplacementInput(DeliveryLineInput):
    expected_version: int = Field(ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=500)
    delivery_date: str = Field(min_length=10, max_length=10)
    inventory_mode: Literal["sync", "skip"] = "sync"
    confirm_inventory_shortage: bool = Field(default=False, strict=True)


class VoidDeliveryInput(StrictDTO):
    expected_version: int = Field(ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=500)


class DeliveryPolicy(StrictDTO):
    mode: Literal["INTEGER_ONLY", "DECIMAL_ALLOWED", "UNKNOWN"]
    canonical_unit: str | None
    warning_codes: list[str]
    version: str


class DeliveryInventorySnapshot(StrictDTO):
    state: Literal["tracked", "skipped", "unmanaged", "unlinked"]
    material_id: UUID | None
    canonical_unit: str | None
    quantity: str
    movement_id: UUID | None
    reason: str | None
    mode: Literal["sync", "skip"]
    shortage_confirmed: bool


class DeliveryLine(StrictDTO):
    order_id: UUID | None = None
    revision_id: UUID | None = None
    order_number: str | None = None
    order_line_id: UUID
    line_number: int
    description: str
    quantity: str
    source_unit: str | None
    canonical_unit: str | None
    quantity_policy: DeliveryPolicy
    inventory: DeliveryInventorySnapshot | None = None


class DeliverySummary(StrictDTO):
    id: UUID
    order_id: UUID | None
    customer_id: UUID
    revision_id: UUID | None
    replaces_delivery_id: UUID | None = None
    replacement_reason: str | None = None
    customer_name: str
    order_number: str
    delivery_date: str
    status: Literal["active", "void"]
    version: int
    void_reason: str | None
    created_at: str
    voided_at: str | None


class ReplacementRecord(DeliveryLineInput):
    id: UUID
    delivery_date: str
    reason: str
    status: Literal["active", "void"]


class DeliveryDetail(DeliverySummary):
    lines: list[DeliveryLine]
    replacements: list[ReplacementRecord] = Field(default_factory=list)


class DeliveryPage(StrictDTO):
    items: list[DeliverySummary]
    next_cursor: str | None


@router.post(
    "/deliveries",
    operation_id="createDelivery",
    response_model=DeliveryDetail,
    response_model_exclude_unset=True,
)
def create(body: DeliveryInput, request: Request, actor: CurrentActor, idempotency_key: CommandKey):
    return services(request).deliveries.create(actor, idempotency_key, body.model_dump(mode="json"))


@router.get("/deliveries", operation_id="listDeliveries", response_model=DeliveryPage)
def list_deliveries(
    request: Request,
    actor: CurrentActor,
    customer_id: UUID | None = None,
    cursor: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    order_id: UUID | None = None,
):
    return services(request).deliveries.list(actor, customer_id, cursor, limit, order_id)


@router.get(
    "/deliveries/{delivery_id}",
    operation_id="getDelivery",
    response_model=DeliveryDetail,
    response_model_exclude_unset=True,
)
def detail(delivery_id: UUID, request: Request, actor: CurrentActor):
    return services(request).deliveries.detail(actor, delivery_id)


@router.post(
    "/deliveries/{delivery_id}/void",
    operation_id="voidDelivery",
    response_model=DeliveryDetail,
    response_model_exclude_unset=True,
)
def void(
    delivery_id: UUID,
    body: VoidDeliveryInput,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.void(
        actor, idempotency_key, delivery_id, body.expected_version, body.reason
    )


@router.get(
    "/deliveries/{delivery_id}/print", operation_id="printDelivery", response_class=HTMLResponse
)
def print_delivery(
    delivery_id: UUID,
    request: Request,
    actor: CurrentActor,
    locale: Literal["zh-CN", "en"] = "zh-CN",
):
    delivery, config, version = services(request).delivery_layouts.printable(actor, delivery_id)
    if version == 0:
        from factoryflow.modules.fulfillment.adapters.print_renderer import localized_defaults

        config = localized_defaults(locale)
    return print_response(render_delivery(delivery, config, version, locale=locale))


@router.post(
    "/deliveries/{delivery_id}/replacements",
    operation_id="replaceDelivery",
    response_model=DeliveryDetail,
    response_model_exclude_unset=True,
)
def replace_delivery(
    delivery_id: UUID,
    body: ReplacementInput,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.replace(
        actor, idempotency_key, delivery_id, body.model_dump(mode="json")
    )


@router.post(
    "/deliveries/{delivery_id}/void-replacement",
    operation_id="voidReplacement",
    response_model=DeliveryDetail,
    response_model_exclude_unset=True,
)
def void_replacement(
    delivery_id: UUID,
    body: VoidDeliveryInput,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.void(
        actor, idempotency_key, delivery_id, body.expected_version, body.reason, replacement=True
    )


class AdjustmentReason(StrictDTO):
    reason: str = Field(min_length=1, max_length=500)
    business_date: str = Field(min_length=10, max_length=10)


class ShortClosureInput(AdjustmentReason, DeliveryLineInput):
    expected_version: int = Field(ge=1, strict=True)


class CustomerReturnInput(AdjustmentReason, DeliveryLineInput):
    restock: bool = Field(strict=True)
    purpose: Literal["return", "exchange"] = "return"


class AdjustmentReversal(AdjustmentReason):
    actor_id: UUID
    created_at: str


class FulfillmentAdjustment(AdjustmentReversal, DeliveryLineInput):
    id: UUID
    kind: Literal["return", "exchange", "short_close"]
    order_id: UUID
    revision_id: UUID
    delivery_id: UUID | None
    restock: bool
    reversal: AdjustmentReversal | None


@router.get(
    "/orders/{order_id}/short-closures",
    operation_id="orderShortClosures",
    response_model=list[FulfillmentAdjustment],
)
def closures(order_id: UUID, request: Request, actor: CurrentActor):
    return services(request).deliveries.adjustments.history(actor, order_id=order_id)


@router.post(
    "/orders/{order_id}/short-closures",
    operation_id="closeUnshipped",
    response_model=FulfillmentAdjustment,
)
def short_close(
    order_id: UUID,
    body: ShortClosureInput,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.adjustments.close(
        actor, idempotency_key, order_id, body.model_dump(mode="json")
    )


@router.get(
    "/deliveries/{delivery_id}/returns",
    operation_id="listCustomerReturns",
    response_model=list[FulfillmentAdjustment],
)
def returns(delivery_id: UUID, request: Request, actor: CurrentActor):
    return services(request).deliveries.adjustments.history(actor, delivery_id=delivery_id)


@router.post(
    "/deliveries/{delivery_id}/returns",
    operation_id="receiveCustomerReturn",
    response_model=FulfillmentAdjustment,
)
def customer_return(
    delivery_id: UUID,
    body: CustomerReturnInput,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.adjustments.receive(
        actor, idempotency_key, delivery_id, body.model_dump(mode="json")
    )


@router.post(
    "/fulfillment-adjustments/{adjustment_id}/reverse",
    operation_id="reverseFulfillmentAdjustment",
    response_model=FulfillmentAdjustment,
)
def reverse_adjustment(
    adjustment_id: UUID,
    body: AdjustmentReason,
    request: Request,
    actor: CurrentActor,
    idempotency_key: CommandKey,
):
    return services(request).deliveries.adjustments.reverse(
        actor, idempotency_key, adjustment_id, body.model_dump(mode="json")
    )
