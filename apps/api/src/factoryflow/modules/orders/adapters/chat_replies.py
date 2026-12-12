"""Receipts from a trusted chat host, kept separate from model-callable order tools."""

import hashlib
import hmac
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from factoryflow.kernel.contracts import BusinessError
from factoryflow.modules.identity.public import require_active
from factoryflow.modules.orders.application.chat_reading_answers import resolves_question
from factoryflow.platform.database import Journal


class ChatReplies:
    def __init__(self, transaction):
        self.transaction = transaction

    def actor(self, grant, purpose):
        if grant.purpose != purpose:
            raise BusinessError("CHAT_ACCESS_DENIED", 403)
        with self.transaction() as work:
            return require_active(work.chat.conn, grant)

    def observe(self, grant, prepared_id, event):
        """The trusted host authenticates the sender and observes both conversation messages."""
        if grant.purpose != "approval":
            raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
        with self.transaction() as work:
            # The authenticated grant carries the two IDs for a scoped lookup. As in
            # confirm, lock the source before rechecking the live grant in this transaction.
            prepared = work.chat.get(grant, prepared_id, event["client"], event["conversation_id"])
            work.chat.lock(grant, prepared["source_id"])
            actor = require_active(work.chat.conn, grant)
            now = work.chat.now()
            shown = event["shown_at"]
            replied = event["replied_at"]
            if not (datetime.fromisoformat(prepared["created_at"]) <= shown <= replied <= now):
                raise BusinessError("CHAT_REPLY_TIME_INVALID", 409)
            if now >= datetime.fromisoformat(prepared["expires_at"]):
                raise BusinessError("CHAT_PREPARED_EXPIRED", 409)
            latest = work.chat.latest(
                actor, prepared["source_id"], event["client"], event["conversation_id"]
            )
            if latest["prepared_id"] != str(prepared_id):
                raise BusinessError("CHAT_SUPERSEDED", 409)
            digest = hashlib.sha256(event["displayed_text"].encode("utf-8")).hexdigest()
            if (
                event["shown_message_id"] == event["reply_message_id"]
                or not hmac.compare_digest(digest, prepared["sha256"])
                or event["displayed_text"] != prepared["text"]
            ):
                raise BusinessError("CHAT_CARD_MISMATCH", 409)
            observed = {
                "event_id": event["reply_message_id"],
                "shown_message_id": event["shown_message_id"],
                "client": event["client"],
                "conversation_id": event["conversation_id"],
                "sender_id": event["sender_id"],
                "shown_at": shown.isoformat(),
                "replied_at": replied.isoformat(),
                "prepared_id": str(prepared_id),
                "card_sha256": digest,
                "reply": event["reply"],
                "actor_id": str(actor.user_id),
            }
            if event["author_role"] != "user" or not observed["reply"].strip():
                raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
            message_key = uuid5(
                NAMESPACE_URL,
                "\0".join([event["client"], event["conversation_id"], event["reply_message_id"]]),
            )
            journal = Journal(work.chat.conn)
            if journal.claim(actor, "chat.host.message", message_key, observed) is None:
                journal.finish(
                    actor, "chat.host.message", message_key, {"prepared_id": str(prepared_id)}
                )
            previous = journal.claim(actor, "chat.host.reply", prepared_id, observed)
            if previous is None:
                journal.finish(actor, "chat.host.reply", prepared_id, observed)
                journal.audit(actor, "chat.host.reply", prepared_id)
            return {"received": True, "prepared_id": str(prepared_id)}

    @staticmethod
    def _read(work, actor, grant, prepared):
        if grant.purpose != "order" or require_active(work.chat.conn, grant) != actor:
            raise BusinessError("CHAT_ACCESS_DENIED", 403)
        observed = Journal(work.chat.conn).read_result(
            actor, "chat.host.reply", UUID(prepared["prepared_id"])
        )
        if not observed or any(
            observed[k] != prepared[p]
            for k, p in (
                ("actor_id", "actor_id"),
                ("card_sha256", "sha256"),
                ("conversation_id", "conversation_id"),
                ("client", "client"),
            )
        ):
            raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
        return observed

    def approve(self, work, actor, grant, prepared):
        observed = self._read(work, actor, grant, prepared)
        if observed["reply"].strip() not in {"确认", "确认这张"}:
            raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
        return observed

    @staticmethod
    def client_relay(reply):
        """Accept the current user turn relayed by the paired client without a sender ID."""

        def validate(work, actor, grant, prepared):
            if (
                reply != "确认这张"
                or grant.purpose != "approval"
                or require_active(work.chat.conn, grant) != actor
            ):
                raise BusinessError("CHAT_HUMAN_APPROVAL_REQUIRED", 403)
            return {
                "confirmation_evidence": "client_relay",
                "reply": reply,
                "prepared_id": prepared["prepared_id"],
                "card_sha256": prepared["sha256"],
                "client": prepared["client"],
                "conversation_id": prepared["conversation_id"],
            }

        return validate

    def answers(self, grant, proposed):
        def verified(work, actor, previous):
            event = self._read(work, actor, grant, previous)
            questions = previous["unresolved_questions"]
            actual_reply = event["reply"].strip()
            if actual_reply in {"确认", "确认这张"} or not proposed:
                return []
            # For one open question the whole answer is unambiguous. For several,
            # the user can number answers in the same order as the original FF card.
            lines = actual_reply.splitlines()
            allowed = {}
            for index, question in enumerate(previous["questions"], start=1):
                if question not in questions:
                    continue
                if len(questions) == 1:
                    allowed[(question["code"], question["field"])] = actual_reply
                    continue
                prefixes = (f"{index}. ", f"{index}、", f"{index}：", f"{index}: ")
                for line in lines:
                    for prefix in prefixes:
                        if line.startswith(prefix):
                            allowed[(question["code"], question["field"])] = line[
                                len(prefix) :
                            ].strip()
            return [
                answer
                for answer in proposed
                if allowed.get((answer["code"], answer["field"])) == answer["answer"]
                and resolves_question(answer["code"], answer["answer"])
            ]

        return verified
