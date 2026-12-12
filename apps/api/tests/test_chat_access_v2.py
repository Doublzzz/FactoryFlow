"""Order-chat opt-in, least privilege, revocation and transaction boundaries."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from uuid import UUID, uuid4

import pytest
from factoryflow.kernel.contracts import Actor, BusinessError
from factoryflow.modules.identity.public import ChatAccess, ChatGrant, require_active
from sqlalchemy import text


def access(pg):
    return ChatAccess(pg.runtime.engine.begin)


def denied(call, code="CHAT_ACCESS_DENIED"):
    with pytest.raises(BusinessError) as error:
        call()
    assert error.value.code == code


def test_default_closed_and_real_admin_only(pg):
    service = access(pg)
    assert service.status(pg.actor) == {"enabled": False, "actor_id": None}
    for actor in [
        replace(pg.actor, role="operator"),
        replace(pg.actor, user_id=uuid4()),
        replace(pg.actor, organization_id=uuid4()),
        replace(pg.actor, username="not-the-admin"),
    ]:
        for method in [service.status, service.enable, service.disable]:
            denied(lambda method=method, actor=actor: method(actor), "ADMIN_REQUIRED")
    denied(lambda: service.authenticate("ffchat_" + "x" * 64))


def test_credential_separation_one_time_display_and_hash_only(pg):
    service = access(pg)
    enabled = service.enable(pg.actor)
    grant = service.authenticate(enabled["credential"])
    approval = service.authenticate_approval(enabled["approval_credential"])
    assert isinstance(grant, ChatGrant) and not isinstance(grant, Actor)
    assert grant.purpose == "order" and approval.purpose == "approval"
    assert grant.user_id == approval.user_id != pg.actor.user_id
    assert enabled["credential"] not in repr(grant)
    assert "credential" not in service.status(pg.actor)
    again = service.enable(pg.actor)
    assert again["credential"] is None and again["approval_credential"] is None
    denied(lambda: service.authenticate(enabled["approval_credential"]))
    denied(lambda: service.authenticate_approval(enabled["credential"]))
    with pg.runtime.engine.begin() as conn:
        actor = require_active(conn, grant)
        assert actor.role == "operator"
        denied(lambda: require_active(conn, actor))
        denied(lambda: require_active(conn, replace(grant, purpose="approval")))
        stored = conn.execute(
            text(
                "SELECT result::text FROM command_results "
                "WHERE command_type='identity.chat_order_access'"
            )
        )
        assert all(
            enabled["credential"] not in row[0] and enabled["approval_credential"] not in row[0]
            for row in stored
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM sessions WHERE user_id=:id"), {"id": actor.user_id}
            ).scalar_one()
            == 0
        )
    # The chat secret is not an ordinary FF session or password.
    denied(lambda: pg.runtime.identity.authenticate(enabled["credential"]), "LOGIN_REQUIRED")
    denied(lambda: pg.runtime.identity.login(actor.username, enabled["credential"]), "AUTH_FAILED")


def test_disable_and_rotation_revoke_existing_grants(pg):
    service = access(pg)
    enabled = service.enable(pg.actor)
    grant = service.authenticate(enabled["credential"])
    approval = service.authenticate_approval(enabled["approval_credential"])
    service.disable(pg.actor)
    for previous in [grant, approval]:
        with pg.runtime.engine.begin() as conn:
            denied(lambda previous=previous: require_active(conn, previous))
    denied(lambda: service.authenticate(enabled["credential"]))
    reopened = service.enable(pg.actor)
    assert reopened["actor_id"] == enabled["actor_id"]
    assert reopened["credential"] != enabled["credential"]
    current = service.authenticate(reopened["credential"])
    rotated = service.enable(pg.actor, regenerate=True)
    assert rotated["actor_id"] == reopened["actor_id"]
    with pg.runtime.engine.begin() as conn:
        denied(lambda: require_active(conn, current))
    denied(lambda: service.authenticate_approval(enabled["approval_credential"]))
    with pg.runtime.engine.begin() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM users WHERE role='operator'")).scalar_one() == 1
        )


def test_forged_or_foreign_grant_is_rejected(pg):
    service = access(pg)
    enabled = service.enable(pg.actor)
    grant = service.authenticate(enabled["credential"])
    for fake in [
        replace(grant, organization_id=uuid4()),
        replace(grant, user_id=uuid4()),
        replace(grant, _digest="0" * 64),
    ]:
        with pg.runtime.engine.begin() as conn:
            denied(lambda fake=fake: require_active(conn, fake))


def test_enable_rolls_back_actor_journal_and_audit(pg, monkeypatch):
    from factoryflow.modules.identity.adapters import chat_access

    def fail(*args):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(chat_access.Journal, "audit", fail)
    with pytest.raises(RuntimeError, match="synthetic audit failure"):
        access(pg).enable(pg.actor)
    assert not access(pg).status(pg.actor)["enabled"]
    with pg.runtime.engine.begin() as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM users WHERE role='operator'")).scalar_one() == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM command_results "
                    "WHERE command_type='identity.chat_order_access'"
                )
            ).scalar_one()
            == 0
        )


def test_disable_serializes_against_final_order_transaction(pg):
    service = access(pg)
    enabled = service.enable(pg.actor)
    grant = service.authenticate(enabled["credential"])
    started = Event()

    def disable():
        started.set()
        return service.disable(pg.actor)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pg.runtime.engine.begin() as conn:
            require_active(conn, grant)
            future = pool.submit(disable)
            assert started.wait(2)
            # Verify at the database that the competing transaction is waiting.
            import time

            for _ in range(100):
                waiting = conn.execute(
                    text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted")
                ).scalar_one()
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting and not future.done()
        assert future.result(timeout=3)["enabled"] is False
    with pg.runtime.engine.begin() as conn:
        denied(lambda: require_active(conn, grant))


def test_concurrent_enable_creates_one_operator(pg):
    service = access(pg)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.enable(pg.actor), range(2)))
    assert sum(result["credential"] is not None for result in results) == 1
    assert len({UUID(result["actor_id"]) for result in results}) == 1
