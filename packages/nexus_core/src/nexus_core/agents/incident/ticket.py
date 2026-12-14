"""Pause before opening a GitHub issue. Resume posts the stored report."""

import asyncio
import uuid
from typing import Any, Protocol, TypedDict, cast

from langgraph.graph import START, StateGraph
from langgraph.types import interrupt

from nexus_core.actions.github_issue import ISSUE_TITLE
from nexus_core.actions.targets import GITHUB_ISSUE, issue_payload
from nexus_core.agents.incident.deps import IncidentDeps


class TicketState(TypedDict, total=False):
    org_id: str
    owner: str
    repo: str
    actor: str
    body: str
    target: str
    action_id: str
    status: str
    posted: bool


class CompiledTicket(Protocol):
    async def ainvoke(self, state: Any, config: dict[str, Any]) -> dict[str, Any]: ...


def build_ticket_graph(deps: IncidentDeps, *, checkpointer: Any) -> CompiledTicket:
    """Propose the issue, then wait. The checkpointer keeps the report."""
    builder = StateGraph(TicketState)
    builder.add_node("propose", _limit(_propose(deps)))
    builder.add_node("approve", _limit(_approve(deps)))
    builder.add_edge(START, "propose")
    builder.add_edge("propose", "approve")
    compiled = builder.compile(checkpointer=checkpointer)
    return cast(CompiledTicket, compiled)


def _limit(node: Any) -> Any:
    async def _run(state: TicketState) -> dict[str, object]:
        try:
            result = await asyncio.wait_for(node(state), timeout=30)
        except TimeoutError:
            return {"status": "failed", "posted": False}
        return cast(dict[str, object], result)

    return _run


def _propose(deps: IncidentDeps) -> Any:
    async def _run(state: TicketState) -> dict[str, object]:
        if state.get("status") == "failed" or state.get("action_id"):
            return {}
        owner = str(state.get("owner") or "")
        repo = str(state.get("repo") or "")
        body = str(state.get("body") or "")
        action_id = await deps.gate.propose(
            org_id=uuid.UUID(str(state.get("org_id"))),
            target=str(state.get("target") or ""),
            payload=issue_payload(owner, repo, ISSUE_TITLE, body),
            actor=_actor(state.get("actor")),
            trace_id=None,
            action_type=GITHUB_ISSUE,
        )
        return {"action_id": str(action_id)}

    return _run


def _approve(deps: IncidentDeps) -> Any:
    async def _run(state: TicketState) -> dict[str, object]:
        if state.get("status") == "failed":
            return {}
        raw_action = state.get("action_id")
        if not isinstance(raw_action, str):
            return {"status": "failed", "posted": False}
        action_id = uuid.UUID(raw_action)
        decision = interrupt({"action_id": raw_action, "status": "pending_approval"})
        approved = isinstance(decision, dict) and decision.get("approved") is True
        actor = _actor(decision.get("actor") if isinstance(decision, dict) else None)
        if not approved:
            await deps.gate.reject(action_id, actor=actor)
            return {"status": "rejected", "posted": False}
        await deps.gate.approve(action_id, actor=actor)
        try:
            await deps.poster.post(
                owner=str(state.get("owner") or ""),
                repo=str(state.get("repo") or ""),
                title=ISSUE_TITLE,
                body=str(state.get("body") or ""),
            )
        except Exception:
            await deps.gate.finish(action_id, ok=False, actor=actor)
            return {"status": "failed", "posted": False}
        await deps.gate.finish(action_id, ok=True, actor=actor)
        return {"status": "executed", "posted": True}

    return _run


def _actor(value: object) -> str:
    if not isinstance(value, str):
        return "unknown"
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 80 or any(ord(char) < 32 for char in cleaned):
        return "unknown"
    return cleaned
