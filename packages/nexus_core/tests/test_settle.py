"""Approval posts the stored text and does not replace it."""

import uuid

import pytest

from nexus_core.actions.dispatch import GithubDispatcher, comment_fields
from nexus_core.actions.memory import MemoryActionGate
from nexus_core.actions.settle import HeldAction, settle
from nexus_core.actions.targets import GITHUB_ISSUE, comment_payload, comment_target, issue_payload
from nexus_core.db.enums import ActionStatus


async def test_rejection_does_not_post() -> None:
    gate, held = await _pending("stored comment")
    poster = _Poster()
    status = await settle(gate, poster, held, approved=False, actor="ada@example.com")
    assert status == "rejected"
    assert poster.bodies == []
    assert gate.actions[held.action_id].status is ActionStatus.REJECTED


async def test_approval_posts_the_stored_body() -> None:
    gate, held = await _pending("stored comment")
    poster = _Poster()
    status = await settle(gate, poster, held, approved=True, actor="ada@example.com")
    assert status == "executed"
    assert poster.bodies == ["stored comment"]
    assert "pwned" not in poster.bodies


async def test_a_post_that_cannot_start_stays_pending() -> None:
    gate, held = await _pending("stored comment")
    poster = GithubDispatcher("")
    with pytest.raises(ValueError, match="action cannot be posted"):
        await settle(gate, poster, held, approved=True, actor="ada@example.com")
    assert gate.actions[held.action_id].status is ActionStatus.PENDING_APPROVAL


async def test_a_failed_post_is_not_executed() -> None:
    gate, held = await _pending("stored comment")
    poster = _Poster(fail=True)
    status = await settle(gate, poster, held, approved=True, actor="ada@example.com")
    assert status == "failed"
    assert poster.bodies == ["stored comment"]
    assert gate.actions[held.action_id].status is ActionStatus.FAILED


async def test_an_unknown_action_is_not_approved() -> None:
    gate, held = await _pending("stored comment", action_type="other")
    poster = _Poster()
    with pytest.raises(ValueError, match="action cannot be posted"):
        await settle(gate, poster, held, approved=True, actor="ada@example.com")
    assert poster.bodies == []
    assert gate.actions[held.action_id].status is ActionStatus.PENDING_APPROVAL


def test_dispatcher_refuses_a_bad_repository_without_posting() -> None:
    payload = comment_payload("acme", "billing", 4, "stored comment")
    payload["owner"] = "../evil"
    action = _held(payload, "github_pr_comment")
    assert GithubDispatcher("token").can_post(action) is False
    payload["owner"] = "acme"
    payload["pull_number"] = True
    assert comment_fields(payload) is None
    issue = issue_payload("acme", "billing", "Incident timeline", "stored report")
    issue_action = _held(issue, GITHUB_ISSUE)
    assert GithubDispatcher("token").can_post(issue_action) is True
    assert GithubDispatcher("").can_post(issue_action) is False


async def _pending(
    body: str,
    action_type: str = "github_pr_comment",
) -> tuple[MemoryActionGate, HeldAction]:
    gate = MemoryActionGate()
    payload = comment_payload("acme", "billing", 4, body)
    org_id = uuid.uuid4()
    target = comment_target("acme", "billing", 4)
    action_id = await gate.propose(
        org_id=org_id,
        target=target,
        payload=payload,
        actor="ada@example.com",
        trace_id=None,
        action_type=action_type,
    )
    held = HeldAction(
        action_id=action_id,
        org_id=org_id,
        action_type=action_type,
        target=target,
        payload=payload,
        status=ActionStatus.PENDING_APPROVAL,
    )
    return gate, held


def _held(payload: dict[str, object], action_type: str) -> HeldAction:
    return HeldAction(
        action_id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        action_type=action_type,
        target="github:pr:acme/billing#4",
        payload=payload,
        status=ActionStatus.PENDING_APPROVAL,
    )


class _Poster:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.bodies: list[str] = []

    def can_post(self, action: HeldAction) -> bool:
        return isinstance(action.payload.get("body"), str)

    async def post(self, action: HeldAction) -> None:
        body = action.payload.get("body")
        self.bodies.append(body if isinstance(body, str) else "")
        if self.fail:
            raise RuntimeError("github is down")
