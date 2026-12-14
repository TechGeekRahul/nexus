"""In-memory approval gate. Tests use it so a review never opens Postgres."""

import uuid
from dataclasses import dataclass, field

from nexus_core.actions.status import next_status
from nexus_core.actions.targets import GITHUB_PR_COMMENT
from nexus_core.db.enums import ActionStatus


@dataclass
class MemoryAction:
    action_id: uuid.UUID
    org_id: uuid.UUID
    target: str
    payload: dict[str, object]
    status: ActionStatus
    trace_id: str | None
    action_type: str = GITHUB_PR_COMMENT


@dataclass
class AuditEvent:
    org_id: uuid.UUID
    actor: str
    event: str
    target: str
    action_id: uuid.UUID


@dataclass
class MemoryActionGate:
    """One process. A pending target is not inserted twice."""

    actions: dict[uuid.UUID, MemoryAction] = field(default_factory=dict)
    audits: list[AuditEvent] = field(default_factory=list)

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
        for action in self.actions.values():
            if (
                action.org_id == org_id
                and action.target == target
                and action.action_type == action_type
                and action.status is ActionStatus.PENDING_APPROVAL
            ):
                return action.action_id
        action_id = uuid.uuid4()
        self.actions[action_id] = MemoryAction(
            action_id=action_id,
            org_id=org_id,
            target=target,
            payload=dict(payload),
            status=ActionStatus.PENDING_APPROVAL,
            trace_id=trace_id,
            action_type=action_type,
        )
        self._audit(org_id, actor, "action_proposed", target, action_id)
        return action_id

    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None:
        self._move(action_id, "reject", "action_rejected", actor)

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None:
        self._move(action_id, "approve", "action_approved", actor)

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None:
        event = "execute" if ok else "fail"
        audit = "action_executed" if ok else "action_failed"
        self._move(action_id, event, audit, actor)

    def _move(self, action_id: uuid.UUID, event: str, audit_event: str, actor: str) -> None:
        action = self.actions.get(action_id)
        if action is None:
            raise ValueError("action cannot change")
        action.status = next_status(action.status, event)
        self._audit(action.org_id, actor, audit_event, action.target, action_id)

    def _audit(
        self,
        org_id: uuid.UUID,
        actor: str,
        event: str,
        target: str,
        action_id: uuid.UUID,
    ) -> None:
        self.audits.append(
            AuditEvent(
                org_id=org_id,
                actor=actor,
                event=event,
                target=target,
                action_id=action_id,
            )
        )
