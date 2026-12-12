"""Client callback for a new user message replying to a displayed FF card."""

import hashlib
import re
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from factoryflow_mcp.api import ReadError


def check_chat_origin(origin: str):
    try:
        url = urlsplit(origin)
        if (
            url.scheme == "http"
            and url.hostname == "127.0.0.1"
            and url.port
            and not any([url.username, url.password, url.path, url.query, url.fragment])
        ):
            return
    except (TypeError, ValueError):
        pass
    raise ValueError("API_URL_MUST_BE_EXPLICIT_LOOPBACK_ORIGIN")


def check_reply_pair(api_url, credential, approval_credential, *, transport=None):
    """Read-only preflight. Keep both credentials and the pairing marker out of tool results."""
    if not approval_credential:
        return "host_callback_required"
    check_chat_origin(api_url)
    markers = []
    with httpx.Client(
        base_url=api_url, trust_env=False, follow_redirects=False, transport=transport, timeout=5
    ) as connection:
        for role, key in (("order", credential), ("approval", approval_credential)):
            try:
                response = connection.get(
                    f"/api/v1/chat-orders/connection/{role}",
                    headers={"Authorization": "Bearer " + key},
                )
                if response.status_code in (401, 403):
                    return "credentials_rejected"
                if response.status_code == 404:
                    return "unsupported"
                if response.status_code != 200:
                    return "unavailable"
                marker = response.json()
                if not isinstance(marker, dict) or not isinstance(marker.get("pair_id"), str):
                    return "unavailable"
                markers.append(UUID(marker["pair_id"]))
            except (httpx.HTTPError, ValueError):
                return "unavailable"
    return "paired" if markers[0] == markers[1] else "pair_mismatch"


def relay_user_reply(
    *,
    api_url,
    approval_credential,
    client,
    conversation_id,
    prepared_id,
    displayed_text,
    author_role,
    reply_text,
    transport=None,
):
    """Run in the paired client's user-message handler, using its displayed card."""
    if author_role != "user" or reply_text != "确认这张":
        return None
    return relay_card_reply(
        api_url=api_url,
        approval_credential=approval_credential,
        client=client,
        conversation_id=conversation_id,
        prepared_id=prepared_id,
        displayed_text=displayed_text,
        reply_text=reply_text,
        transport=transport,
    )


def relay_card_reply(
    *,
    api_url,
    approval_credential,
    client,
    conversation_id,
    prepared_id,
    displayed_text,
    reply_text,
    transport=None,
):
    """Forward a paired client's quotation. The receipt records client_relay."""
    if reply_text != "确认这张" or not displayed_text:
        raise ReadError("CHAT_HUMAN_APPROVAL_REQUIRED")
    check_chat_origin(api_url)
    if not re.fullmatch(r"ffapprove_[A-Za-z0-9_-]{40,190}", approval_credential):
        raise ValueError("INVALID_PAIRED_CLIENT_CREDENTIAL")
    identifier = str(UUID(str(prepared_id)))
    digest = hashlib.sha256(displayed_text.encode("utf-8")).hexdigest()
    with httpx.Client(
        base_url=api_url, trust_env=False, follow_redirects=False, transport=transport, timeout=30
    ) as connection:
        try:
            response = connection.post(
                f"/api/v1/chat-orders/{identifier}/confirm",
                headers={"Authorization": "Bearer " + approval_credential},
                json={
                    "client": client,
                    "conversation_id": conversation_id,
                    "card_sha256": digest,
                    "user_reply": reply_text,
                },
            )
        except httpx.HTTPError:
            raise ReadError("CONFIRMATION_OUTCOME_UNKNOWN") from None
    try:
        result = response.json()
    except ValueError:
        raise ReadError("INVALID_UPSTREAM_RESPONSE") from None
    if not isinstance(result, dict):
        raise ReadError("INVALID_UPSTREAM_RESPONSE")
    if response.status_code != 200:
        code = result.get("code")
        raise ReadError(
            code
            if isinstance(code, str) and re.fullmatch(r"[A-Z_]{1,64}", code)
            else "CONFIRMATION_OUTCOME_UNKNOWN"
        )
    if (
        result.get("prepared_id") != identifier
        or result.get("card_sha256") != digest
        or result.get("client") != client
    ):
        raise ReadError("INVALID_UPSTREAM_RESPONSE")
    return result
