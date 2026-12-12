"""Order-chat access state in the existing append-only command journal."""

import secrets
from uuid import UUID, uuid7

from factoryflow.kernel.contracts import Actor, BusinessError
from factoryflow.modules.identity.adapters.repository import IdentityRepository
from factoryflow.modules.identity.application.chat_access import ChatGrant
from factoryflow.modules.identity.application.service import token_digest
from factoryflow.modules.identity.domain.passwords import hash_password
from factoryflow.platform.database import Journal
from sqlalchemy import text

STATE_COMMAND = "identity.chat_order_access"


def lock_organization(conn, organization_id: UUID):
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"{organization_id}:chat_order_access"},
    )


def require_admin(conn, actor: Actor):
    if not isinstance(actor, Actor) or actor.role != "admin":
        raise BusinessError("ADMIN_REQUIRED", 403)
    row = conn.execute(
        text(
            "SELECT id FROM users WHERE organization_id=:org AND id=:id "
            "AND active AND role='admin' AND username=:name FOR SHARE"
        ),
        {"org": actor.organization_id, "id": actor.user_id, "name": actor.username},
    ).first()
    if row is None:
        raise BusinessError("ADMIN_REQUIRED", 403)


def latest_state(conn, organization_id: UUID):
    return conn.execute(
        text(
            "SELECT result FROM command_results WHERE organization_id=:org "
            "AND command_type=:command ORDER BY (result->>'revision')::bigint DESC LIMIT 1"
        ),
        {"org": organization_id, "command": STATE_COMMAND},
    ).scalar_one_or_none()


def credential_organization(conn, digest: str, purpose: str):
    # Disabled/replaced credentials are checked again after acquiring the org lock.
    return conn.execute(
        text(
            "SELECT organization_id FROM command_results WHERE command_type=:command "
            "AND result->>:hash_field=:digest LIMIT 1"
        ),
        {
            "command": STATE_COMMAND,
            "digest": digest,
            "hash_field": "token_hash" if purpose == "order" else "approval_hash",
        },
    ).scalar_one_or_none()


def active_operator(conn, organization_id: UUID, user_id: UUID):
    row = (
        conn.execute(
            text(
                "SELECT id,organization_id,username,role FROM users "
                "WHERE organization_id=:org AND id=:id AND active AND role='operator' FOR SHARE"
            ),
            {"org": organization_id, "id": user_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise BusinessError("CHAT_ACCESS_DENIED", 401)
    return Actor(row["organization_id"], row["id"], row["username"], row["role"])


def require_active(conn, grant: ChatGrant) -> Actor:
    """Revalidate and serialize with disable/rotation in the caller's transaction."""
    if not isinstance(grant, ChatGrant):
        raise BusinessError("CHAT_ACCESS_DENIED", 401)
    lock_organization(conn, grant.organization_id)
    state = latest_state(conn, grant.organization_id)
    if (
        not state
        or not state["enabled"]
        or state["actor_id"] != str(grant.user_id)
        or grant.purpose not in {"order", "approval"}
        or not secrets.compare_digest(
            state["token_hash" if grant.purpose == "order" else "approval_hash"], grant._digest
        )
    ):
        raise BusinessError("CHAT_ACCESS_DENIED", 401)
    return active_operator(conn, grant.organization_id, grant.user_id)


class ChatAccess:
    def __init__(self, transaction):
        self.transaction = transaction

    @staticmethod
    def _status(state):
        return {
            "enabled": bool(state and state["enabled"]),
            "actor_id": state["actor_id"] if state else None,
        }

    def status(self, admin: Actor) -> dict:
        with self.transaction() as conn:
            require_admin(conn, admin)
            lock_organization(conn, admin.organization_id)
            return self._status(latest_state(conn, admin.organization_id))

    def enable(self, admin: Actor, *, regenerate: bool = False) -> dict:
        with self.transaction() as conn:
            require_admin(conn, admin)
            lock_organization(conn, admin.organization_id)
            prior = latest_state(conn, admin.organization_id)
            if prior and prior["enabled"] and not regenerate:
                return {**self._status(prior), "credential": None, "approval_credential": None}
            actor_id = UUID(prior["actor_id"]) if prior else uuid7()
            if not prior:
                operator = Actor(
                    admin.organization_id,
                    actor_id,
                    "chat-order-" + secrets.token_hex(16),
                    "operator",
                )
                # This one-time internal random password is never returned or stored.
                IdentityRepository(conn).create_user(
                    operator, hash_password(secrets.token_urlsafe(48))
                )
            else:
                active_operator(conn, admin.organization_id, actor_id)
            credential = "ffchat_" + secrets.token_urlsafe(48)
            approval = "ffapprove_" + secrets.token_urlsafe(48)
            state = {
                "enabled": True,
                "actor_id": str(actor_id),
                "token_hash": token_digest(credential),
                "approval_hash": token_digest(approval),
            }
            self._append(conn, admin, state)
            return {
                **self._status(state),
                "credential": credential,
                "approval_credential": approval,
            }

    def disable(self, admin: Actor) -> dict:
        with self.transaction() as conn:
            require_admin(conn, admin)
            lock_organization(conn, admin.organization_id)
            prior = latest_state(conn, admin.organization_id)
            if prior and prior["enabled"]:
                self._append(conn, admin, {**prior, "enabled": False})
            return {**self._status(prior), "enabled": False}

    @staticmethod
    def _append(conn, admin, state):
        # A locked sequence avoids process clock/UUID ordering deciding current access.
        prior = latest_state(conn, admin.organization_id)
        state = {**state, "revision": prior["revision"] + 1 if prior else 1}
        journal = Journal(conn)
        key = uuid7()
        journal.claim(admin, STATE_COMMAND, key, state)
        journal.finish(admin, STATE_COMMAND, key, state)
        journal.audit(admin, STATE_COMMAND, UUID(state["actor_id"]))

    def authenticate(self, credential: str) -> ChatGrant:
        return self._authenticate(credential, "order")

    def authenticate_approval(self, approval_credential: str) -> ChatGrant:
        return self._authenticate(approval_credential, "approval")

    def _authenticate(self, credential: str, purpose: str) -> ChatGrant:
        prefix = "ffchat_" if purpose == "order" else "ffapprove_"
        if (
            not isinstance(credential, str)
            or not credential.startswith(prefix)
            or not 40 <= len(credential) <= 200
        ):
            raise BusinessError("CHAT_ACCESS_DENIED", 401)
        digest = token_digest(credential)
        with self.transaction() as conn:
            org = credential_organization(conn, digest, purpose)
            if org is None:
                raise BusinessError("CHAT_ACCESS_DENIED", 401)
            lock_organization(conn, org)
            state = latest_state(conn, org)
            grant = ChatGrant(org, UUID(state["actor_id"]), digest, purpose, state["revision"])
            require_active(conn, grant)
            return grant
