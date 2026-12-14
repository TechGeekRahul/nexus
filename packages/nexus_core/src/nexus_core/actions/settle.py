"""Apply a person's approval. The posted text is the text already stored."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from nexus_core.actions.targets import POSTABLE_ACTIONS
from nexus_core.db.enums import ActionStatus


@dataclass(frozen=True, slots=True)
class HeldAction:
    action_id: uuid.UUID
    org_id: uuid.UUID
    action_type: str
    target: str
    payload: Mapping[str, object]
    status: ActionStatus


class ApprovalGate(Protocol):
    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None: ...


class ActionPoster(Protocol):
    def can_post(self, action: HeldAction) -> bool: ...

    async def post(self, action: HeldAction) -> None: ...


async def settle(
    gate: ApprovalGate,
    poster: ActionPoster,
    action: HeldAction,
    *,
    approved: bool,
    actor: str,
) -> str:
    """Reject, or post the stored payload. A missing post leaves the action pending."""
    if action.status is not ActionStatus.PENDING_APPROVAL:
        raise ValueError("action cannot change")
    if not approved:
        await gate.reject(action.action_id, actor=actor)
        return "rejected"
    if action.action_type not in POSTABLE_ACTIONS or not poster.can_post(action):
        raise ValueError("action cannot be posted")
    await gate.approve(action.action_id, actor=actor)
    try:
        await poster.post(action)
    except Exception:
        await gate.finish(action.action_id, ok=False, actor=actor)
        return "failed"
    await gate.finish(action.action_id, ok=True, actor=actor)
    return "executed"
