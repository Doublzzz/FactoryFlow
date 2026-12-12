"""Chat order gateway. A model-callable credential cannot attest a human reply."""

import hashlib
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import unquote
from uuid import NAMESPACE_URL, UUID, uuid5

from factoryflow.kernel.contracts import Actor, BusinessError
from factoryflow.modules.orders.adapters.http import OrderDetail
from factoryflow.platform.http import ERROR_RESPONSES, StrictDTO, require_actor, services
from fastapi import APIRouter, Depends, Header, Query, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/chat-orders", tags=["Chat orders"], responses=ERROR_RESPONSES)
ActorSession = Annotated[Actor, Depends(require_actor)]
bearer = HTTPBearer(auto_error=False, scheme_name="ChatCredential")
Bearer = Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]
Client = Literal["workbuddy", "doubao", "codex"]
ConversationId = Annotated[str, Field(min_length=1, max_length=200)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ChatConnectionCheck(StrictDTO):
    pair_id: UUID


class Setting(StrictDTO):
    enabled: bool
    actor_id: UUID | None = None


class Issued(Setting):
    credential: str | None = None
    approval_credential: str | None = None


class Rotate(StrictDTO):
    regenerate: bool = False


class Scope(StrictDTO):
    client: Client
    conversation_id: ConversationId


class Answer(StrictDTO):
    code: str = Field(min_length=1, max_length=100)
    field: str = Field(min_length=1, max_length=200)
    answer: str = Field(min_length=1, max_length=2000)


class Question(StrictDTO):
    code: str
    field: str
    prompt: str


class LineChange(StrictDTO):
    due_date: str | None = Field(default=None, max_length=100)
    description: str = Field(default="", max_length=1602)
    item_code: str | None = Field(default=None, max_length=100)
    item_name: str | None = Field(default=None, max_length=500)
    specification: str | None = Field(default=None, max_length=1000)
    quantity: str = Field(max_length=64)
    unit: str | None = Field(default=None, max_length=40)
    source_unit_price: str | None = Field(default=None, max_length=64)
    source_amount: str | None = Field(default=None, max_length=64)


class Changes(StrictDTO):
    order_number: str = Field(default="", max_length=100)
    business_date: str = Field(default="", max_length=20)
    due_date: str | None = Field(default=None, max_length=100)
    currency: str = Field(default="", max_length=10)
    lines: list[LineChange] = Field(default_factory=list, max_length=200)


class AgentReadingLine(StrictDTO):
    model_config = ConfigDict(extra="forbid", strict=True)

    due_date: str | None = Field(default=None, max_length=100)
    item_code: str | None = Field(default=None, max_length=100)
    item_name: str | None = Field(default=None, max_length=500)
    specification: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=1602)
    quantity: str | None = Field(default=None, max_length=64)
    unit: str | None = Field(default=None, max_length=40)
    source_unit_price: str | None = Field(default=None, max_length=64)
    source_amount: str | None = Field(default=None, max_length=64)


class RowEdit(AgentReadingLine):
    """User changes to one row of the draft, numbered from one."""

    line_number: int = Field(ge=1, le=200)


class PrintedRow(StrictDTO):
    model_config = ConfigDict(extra="forbid", strict=True)

    ordinal: int | None = Field(default=None, ge=1, le=10000)
    item_code: str | None = Field(default=None, max_length=100)
    quantity: str | None = Field(default=None, max_length=64)
    due_date: str | None = Field(default=None, max_length=100)
    work_order: str | None = Field(default=None, max_length=200)
    source_amount: str | None = Field(default=None, max_length=64)


class AgentReading(StrictDTO):
    model_config = ConfigDict(extra="forbid", strict=True)

    customer_name: str | None = Field(default=None, max_length=200)
    order_number: str | None = Field(default=None, max_length=100)
    business_date: str | None = Field(default=None, max_length=20)
    due_date: str | None = Field(default=None, max_length=100)
    currency: str | None = Field(default=None, max_length=10)
    printed_total_quantity: str | None = Field(default=None, max_length=64)
    printed_total_amount: str | None = Field(default=None, max_length=64)
    printed_line_count: int | None = Field(default=None, ge=1, le=10000)
    printed_rows: list[PrintedRow] | None = Field(default=None, max_length=200)
    lines: list[AgentReadingLine] = Field(max_length=200)


class Prepare(Scope):
    extraction_id: UUID
    customer_id: UUID | None = None
    previous_id: UUID | None = None
    changes: Changes = Field(default_factory=Changes)
    row_edits: list[RowEdit] = Field(default_factory=list, max_length=200)
    answers: list[Answer] = Field(default_factory=list, max_length=500)
    agent_reading: AgentReading | None = None


class Card(StrictDTO):
    prepared_id: UUID
    source_id: UUID
    extraction_id: UUID
    client: Client
    conversation_id: str
    text: str
    sha256: Digest
    questions: list[Question]
    unresolved_questions: list[Question]
    ready: bool
    created_at: datetime
    expires_at: datetime
    order: dict[str, Any]
    dual_read: dict[str, Any] | None = None


class Confirm(Scope):
    card_sha256: Digest
    user_reply: Literal["确认这张"] | None = None


class Received(StrictDTO):
    source_id: UUID
    original_sha256: Digest
    extraction_id: UUID | None
    order_id: UUID | None
    status: Literal["pending_confirmation", "recognition_failed", "already_confirmed"]


class OrderReceipt(StrictDTO):
    order_id: UUID
    prepared_id: UUID
    source_id: UUID
    extraction_id: UUID
    order_number: str
    customer_name: str
    confirmation_method: Literal["mobile_chat"]
    confirmation_evidence: Literal["client_relay", "host_reply"] = "host_reply"
    client: Client
    card_sha256: Digest
    revision_id: UUID
    confirmed_at: datetime


class Readback(StrictDTO):
    prepared_id: UUID
    outcome: Literal["confirmed", "unknown"]
    command_result: OrderReceipt | None


class Recent(StrictDTO):
    items: list[OrderReceipt]


class CustomerOption(StrictDTO):
    id: UUID
    full_name: str


class CustomerOptions(StrictDTO):
    items: list[CustomerOption]
    next_cursor: str | None = None


class HostEvent(Scope):
    author_role: Literal["user"]
    sender_id: str = Field(min_length=1, max_length=200)
    shown_message_id: str = Field(min_length=1, max_length=200)
    reply_message_id: str = Field(min_length=1, max_length=200)
    shown_at: AwareDatetime
    replied_at: AwareDatetime
    displayed_text: str = Field(min_length=1, max_length=800000)
    reply: str = Field(min_length=1, max_length=12000)


class Seen(StrictDTO):
    received: bool
    prepared_id: UUID


def token(auth):
    if auth is None:
        raise BusinessError("CHAT_ACCESS_DENIED", 401)
    return auth.credentials


def chat_user(runtime, auth):
    grant = runtime.chat_access.authenticate(token(auth))
    return grant, runtime.chat_replies.actor(grant, "order")


def take(model, row):
    return {name: row[name] for name in model.model_fields if name in row}


@router.get("/settings", operation_id="getChatOrderSettings", response_model=Setting)
def settings(request: Request, actor: ActorSession):
    return take(Setting, services(request).chat_access.status(actor))


@router.post("/settings/enable", operation_id="enableChatOrderAccess", response_model=Issued)
def enable(body: Rotate, request: Request, actor: ActorSession):
    return take(Issued, services(request).chat_access.enable(actor, regenerate=body.regenerate))


@router.post("/settings/disable", operation_id="disableChatOrderAccess", response_model=Setting)
def disable(request: Request, actor: ActorSession):
    return take(Setting, services(request).chat_access.disable(actor))


@router.get("/recent", operation_id="getRecentChatOrders", response_model=Recent)
def recent(request: Request, actor: ActorSession, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    rows = services(request).chat_orders.recent(actor, limit=limit)
    return {"items": [take(OrderReceipt, row) for row in rows["items"]]}


@router.get(
    "/connection/{purpose}",
    operation_id="checkChatOrderConnection",
    response_model=ChatConnectionCheck,
)
def connection(
    purpose: Literal["order", "approval"], request: Request, response: Response, auth: Bearer
):
    """Read a non-secret pairing marker. Neither role can stand in for the other."""
    access = services(request).chat_access
    authenticate = access.authenticate if purpose == "order" else access.authenticate_approval
    grant = authenticate(token(auth))
    response.headers["Cache-Control"] = "no-store"
    return {"pair_id": uuid5(grant.organization_id, f"chat/{grant.user_id}/{grant.revision}")}


@router.get("/customers", operation_id="findChatOrderCustomers", response_model=CustomerOptions)
def customers(
    request: Request, auth: Bearer, q: Annotated[str, Query(min_length=1, max_length=200)]
):
    runtime = services(request)
    _, actor = chat_user(runtime, auth)
    found = runtime.customers.search(actor, q, limit=20)
    return {
        "items": [take(CustomerOption, row) for row in found["items"]],
        "next_cursor": found["next_cursor"],
    }


@router.get("/lookup", operation_id="lookupChatOrder", response_model=OrderDetail)
def lookup(
    request: Request,
    auth: Bearer,
    customer_id: UUID,
    order_number: Annotated[str, Query(min_length=1, max_length=100)],
):
    runtime = services(request)
    _, actor = chat_user(runtime, auth)
    # Reuse the exact organization/customer/number lookup, including completed
    # and deleted orders. Re-encoded attachments never establish a new identity.
    return runtime.orders.lookup(actor, customer_id, order_number)


def receive(runtime, actor, filename, media_type, content, digest):
    result = runtime.extraction.upload(
        actor,
        uuid5(
            NAMESPACE_URL, f"chat-upload:{actor.organization_id}:{digest}:{filename}:{media_type}"
        ),
        filename,
        media_type,
        content,
        "sales_order",
    )
    if result["original_sha256"] != digest:
        raise BusinessError("EVIDENCE_INTEGRITY_FAILED", 503)
    source_id = UUID(result["source_id"])
    row = runtime.extraction.summary(actor, source_id)
    if row["order_id"] is None and row["extraction_id"] is None:
        runtime.extraction.extract(
            actor, uuid5(NAMESPACE_URL, f"chat-extraction:{source_id}"), source_id
        )
        row = runtime.extraction.summary(actor, source_id)
    status = (
        "already_confirmed"
        if row["order_id"]
        else (
            "pending_confirmation" if row["extraction_status"] == "ready" else "recognition_failed"
        )
    )
    return {
        "source_id": result["source_id"],
        "original_sha256": result["original_sha256"],
        "extraction_id": row["extraction_id"],
        "order_id": row["order_id"],
        "status": status,
    }


@router.post("/originals", operation_id="receiveChatOrderOriginal", response_model=Received)
async def original(
    request: Request,
    auth: Bearer,
    filename: Annotated[str, Header(alias="X-Filename", max_length=2200)],
    digest: Annotated[Digest, Header(alias="X-Content-Sha256")],
    content_type: Annotated[str, Header()],
):
    runtime = services(request)
    _, actor = await run_in_threadpool(chat_user, runtime, auth)
    if content_type not in {"application/pdf", "image/jpeg", "image/png"}:
        raise BusinessError("FILE_TYPE_UNSUPPORTED", 422)
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > 10 * 1024 * 1024:
            raise BusinessError("FILE_TOO_LARGE", 413)
        data.extend(part)
    if hashlib.sha256(data).hexdigest() != digest:
        raise BusinessError("CHAT_ORIGINAL_MISMATCH", 422)
    return await run_in_threadpool(
        receive, runtime, actor, unquote(filename), content_type, bytes(data), digest
    )


@router.post(
    "/prepare",
    operation_id="prepareChatOrder",
    response_model=Card,
    response_model_exclude_unset=True,
)
def prepare(body: Prepare, request: Request, auth: Bearer):
    runtime = services(request)
    grant, actor = chat_user(runtime, auth)
    answers = [a.model_dump() for a in body.answers]
    review_answers = [a for a in answers if a["code"] != "READING_CONFLICT"]
    result = runtime.chat_orders.prepare(
        actor,
        extraction_id=body.extraction_id,
        customer_id=body.customer_id,
        previous_id=body.previous_id,
        changes=body.changes.model_dump(exclude_unset=True),
        row_edits=[edit.model_dump(exclude_unset=True) for edit in body.row_edits],
        client=body.client,
        conversation_id=body.conversation_id,
        answers=answers,
        verified_answers=(
            runtime.chat_replies.answers(grant, review_answers) if review_answers else None
        ),
        original_first=True,
        **(
            {"agent_reading": body.agent_reading.model_dump(exclude_unset=True)}
            if body.agent_reading is not None
            else {}
        ),
    )
    return take(Card, result)


@router.post("/{prepared_id}/host-reply", operation_id="observeChatHostReply", response_model=Seen)
def host_reply(prepared_id: UUID, body: HostEvent, request: Request, auth: Bearer):
    runtime = services(request)
    grant = runtime.chat_access.authenticate_approval(token(auth))
    return runtime.chat_replies.observe(grant, prepared_id, body.model_dump())


@router.post("/{prepared_id}/confirm", operation_id="confirmChatOrder", response_model=OrderReceipt)
def confirm(prepared_id: UUID, body: Confirm, request: Request, auth: Bearer):
    runtime = services(request)
    if body.user_reply is not None:
        grant = runtime.chat_access.authenticate_approval(token(auth))
        actor = runtime.chat_replies.actor(grant, "approval")
        validate = runtime.chat_replies.client_relay(body.user_reply)
    else:
        grant, actor = chat_user(runtime, auth)
        validate = runtime.chat_replies.approve
    result = runtime.chat_orders.confirm(
        actor,
        prepared_id,
        body.card_sha256,
        grant,
        client=body.client,
        conversation_id=body.conversation_id,
        validate_approval=validate,
    )
    return take(OrderReceipt, result)


@router.get("/{prepared_id}/receipt", operation_id="checkChatOrderReceipt", response_model=Readback)
def readback(
    prepared_id: UUID,
    request: Request,
    auth: Bearer,
    client: Client,
    conversation_id: ConversationId,
):
    runtime = services(request)
    _, actor = chat_user(runtime, auth)
    result = runtime.chat_orders.confirmation(
        actor, prepared_id, client=client, conversation_id=conversation_id
    )
    if result["command_result"] is not None:
        result["command_result"] = take(OrderReceipt, result["command_result"])
    return result
