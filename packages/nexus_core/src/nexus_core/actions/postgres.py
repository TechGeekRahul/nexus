"""Postgres approval gate. Updates name the current status, so a pending row cannot execute."""

import uuid
from typing import Any, cast

from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.actions.sql import (
    change_status_statement,
    insert_action_statement,
    insert_audit_statement,
    pending_action_statement,
)
from nexus_core.actions.status import next_status
from nexus_core.actions.targets import GITHUB_PR_COMMENT, POSTABLE_ACTIONS
from nexus_core.db.models import Action


class PostgresActionGate:
    """Writes one action and its audit rows. The caller owns the session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def propose(
        self,
        *,
        org_id: uuid.UUID,
        target: str,
        payload: dict[str, object],
        actor: str,
        trace_id: str | None,
        action_type: str = GITHUB_PR_COMMENT,
    ) -> uuid.UUID:
        existing = (
            await self._session.scalars(pending_action_statement(org_id, target, action_type))
        ).first()
        if existing is not None:
            return existing
        action_id = uuid.uuid4()
        await self._session.execute(
            insert_action_statement(
                action_id=action_id,
                org_id=org_id,
                target=target,
                payload=payload,
                trace_id=trace_id,
                action_type=action_type,
            )
        )
        await self._audit(
            org_id=org_id,
            actor=actor,
            event="action_proposed",
            target=target,
            action_id=action_id,
            trace_id=trace_id,
            action_type=action_type,
        )
        await self._session.commit()
        return action_id

    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None:
        await self._move(action_id, "reject", "action_rejected", actor)

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None:
        await self._move(action_id, "approve", "action_approved", actor)

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None:
        event = "execute" if ok else "fail"
        audit = "action_executed" if ok else "action_failed"
        await self._move(action_id, event, audit, actor)

    async def _move(self, action_id: uuid.UUID, event: str, audit_event: str, actor: str) -> None:
        action = await self._session.get(Action, action_id)
        if action is None or action.type not in POSTABLE_ACTIONS:
            raise ValueError("action cannot change")
        status = next_status(action.status, event)
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                change_status_statement(action_id, current=action.status, status=status)
            ),
        )
        if result.rowcount != 1:
            await self._session.rollback()
            raise ValueError("action cannot change")
        await self._audit(
            org_id=action.org_id,
            actor=actor,
            event=audit_event,
            target=action.target,
            action_id=action_id,
            trace_id=action.trace_id,
            action_type=action.type,
        )
        await self._session.commit()

    async def _audit(
        self,
        *,
        org_id: uuid.UUID,
        actor: str,
        event: str,
        target: str,
        action_id: uuid.UUID,
        trace_id: str | None,
        action_type: str,
    ) -> None:
        await self._session.execute(
            insert_audit_statement(
                audit_id=uuid.uuid4(),
                org_id=org_id,
                actor=actor,
                event=event,
                target=target,
                action_id=action_id,
                trace_id=trace_id,
                action_type=action_type,
            )
        )
