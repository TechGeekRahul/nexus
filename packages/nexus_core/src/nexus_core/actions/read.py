"""Pending actions for one org. The payload is reduced to the text a person reviews."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.actions.settle import HeldAction
from nexus_core.db.enums import ActionStatus
from nexus_core.db.models import Action

PENDING_LIMIT = 40


@dataclass(frozen=True, slots=True)
class PendingAction:
    action_id: uuid.UUID
    action_type: str
    target: str
    status: str
    summary: str


def pending_actions_statement() -> Select[uuid.UUID, str, str, ActionStatus, dict[str, Any]]:
    """Open approvals for one org. The statement does not embed the comment."""
    return (
        select(Action.id, Action.type, Action.target, Action.status, Action.payload_json)
        .where(
            Action.org_id == bindparam("org_id"),
            Action.status == ActionStatus.PENDING_APPROVAL,
        )
        .order_by(Action.created_at.desc(), Action.id)
        .limit(PENDING_LIMIT)
    )


def held_action_statement() -> Select[Action]:
    """One action, and only when it belongs to the caller's org."""
    return select(Action).where(
        Action.id == bindparam("action_id"),
        Action.org_id == bindparam("org_id"),
    )


async def list_pending_actions(session: AsyncSession, *, org_id: uuid.UUID) -> list[PendingAction]:
    rows = (await session.execute(pending_actions_statement(), {"org_id": org_id})).all()
    return [_pending(row) for row in rows]


async def load_held(
    session: AsyncSession,
    *,
    action_id: uuid.UUID,
    org_id: uuid.UUID,
) -> HeldAction | None:
    action = (
        await session.scalars(held_action_statement(), {"action_id": action_id, "org_id": org_id})
    ).first()
    if action is None:
        return None
    return HeldAction(
        action_id=action.id,
        org_id=action.org_id,
        action_type=action.type,
        target=action.target,
        payload=_payload(action.payload_json),
        status=action.status,
    )


def summary_text(payload: Mapping[str, object]) -> str:
    """The comment or issue body, without other control characters."""
    body = payload.get("body")
    if not isinstance(body, str):
        return ""
    kept = "".join(char for char in body if ord(char) >= 32 or char in "\n\r\t")
    return kept.strip()[:4000]


def _pending(row: object) -> PendingAction:
    if isinstance(row, str) or not isinstance(row, Sequence):
        raise ValueError("action row is invalid")
    values = tuple(row)
    if len(values) < 5:
        raise ValueError("action row is invalid")
    action_id, action_type, target, status, payload = values[:5]
    if not isinstance(action_id, uuid.UUID) or not isinstance(action_type, str):
        raise ValueError("action row is invalid")
    if not isinstance(target, str):
        raise ValueError("action row is invalid")
    status_text = status.value if isinstance(status, ActionStatus) else status
    if not isinstance(status_text, str):
        raise ValueError("action row is invalid")
    return PendingAction(
        action_id=action_id,
        action_type=action_type,
        target=target,
        status=status_text,
        summary=summary_text(_payload(payload)),
    )


def _payload(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("action row is invalid")
    return {str(key): item for key, item in value.items()}
