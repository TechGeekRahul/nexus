"""Legal status changes for an external action. The payload is not part of the decision."""

from nexus_core.db.enums import ActionStatus

_TRANSITIONS: dict[tuple[ActionStatus, str], ActionStatus] = {
    (ActionStatus.PENDING_APPROVAL, "reject"): ActionStatus.REJECTED,
    (ActionStatus.PENDING_APPROVAL, "approve"): ActionStatus.APPROVED,
    (ActionStatus.APPROVED, "execute"): ActionStatus.EXECUTED,
    (ActionStatus.APPROVED, "fail"): ActionStatus.FAILED,
}


def next_status(current: ActionStatus, event: str) -> ActionStatus:
    """Return the next status, or reject a change the current status does not allow."""
    found = _TRANSITIONS.get((current, event))
    if found is None:
        raise ValueError("action cannot change")
    return found
