"""Parameterized statements for actions and the audit log. The comment body is a bind value."""

import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import Select
from sqlalchemy.sql.dml import Insert, Update

from nexus_core.actions.targets import GITHUB_PR_COMMENT
from nexus_core.db.enums import ActionStatus
from nexus_core.db.models import Action, AuditLog


def pending_action_statement(
    org_id: uuid.UUID,
    target: str,
    action_type: str = GITHUB_PR_COMMENT,
) -> Select[uuid.UUID]:
    """The open approval for this target, if one already exists."""
    return select(Action.id).where(
        Action.org_id == org_id,
        Action.type == action_type,
        Action.target == target,
        Action.status == ActionStatus.PENDING_APPROVAL,
    )


def insert_action_statement(
    *,
    action_id: uuid.UUID,
    org_id: uuid.UUID,
    target: str,
    payload: dict[str, object],
    trace_id: str | None,
    action_type: str = GITHUB_PR_COMMENT,
) -> Insert:
    return pg_insert(Action).values(
        id=action_id,
        org_id=org_id,
        type=action_type,
        target=target,
        payload_json=payload,
        status=ActionStatus.PENDING_APPROVAL,
        trace_id=trace_id,
    )


def insert_audit_statement(
    *,
    audit_id: uuid.UUID,
    org_id: uuid.UUID,
    actor: str,
    event: str,
    target: str,
    action_id: uuid.UUID,
    trace_id: str | None,
    action_type: str = GITHUB_PR_COMMENT,
) -> Insert:
    """Audit details name the action. They do not copy the comment."""
    details: dict[str, Any] = {"action_id": str(action_id), "type": action_type}
    return pg_insert(AuditLog).values(
        id=audit_id,
        org_id=org_id,
        actor=actor,
        event=event,
        target=target,
        details_json=details,
        trace_id=trace_id,
    )


def change_status_statement(
    action_id: uuid.UUID,
    *,
    current: ActionStatus,
    status: ActionStatus,
) -> Update:
    """Move an action only from the status the caller proved it is in."""
    values: dict[str, object] = {"status": status}
    if status in {ActionStatus.APPROVED, ActionStatus.REJECTED}:
        values["decided_at"] = func.now()
    if status in {ActionStatus.EXECUTED, ActionStatus.FAILED}:
        values["executed_at"] = func.now()
        values["result_json"] = {"posted": status is ActionStatus.EXECUTED}
    return update(Action).where(Action.id == action_id, Action.status == current).values(**values)
