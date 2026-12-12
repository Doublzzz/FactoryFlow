"""Opaque, purpose-bound order-chat authorization context."""

from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True)
class ChatGrant:
    """Possession of a random credential; never a general-purpose Actor."""

    organization_id: UUID
    user_id: UUID
    _digest: str = field(repr=False)
    purpose: str = "order"
    revision: int = 0
