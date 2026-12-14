"""Change-impact graph. It drafts a comment, then waits for approval before posting."""

import asyncio
import uuid
from typing import Any, Protocol, TypedDict, cast

from langgraph.graph import START, StateGraph
from langgraph.types import interrupt

from nexus_core.actions.targets import comment_payload, comment_target
from nexus_core.agents.impact.deps import ImpactDeps
from nexus_core.agents.impact.plan import (
    focus_nodes,
    items_from_state,
    rank_neighbours,
    render_comment,
)
from nexus_core.graph.model import GraphNeighbor


class ImpactState(TypedDict, total=False):
    org_id: str
    owner: str
    repo: str
    pull_number: int
    paths: list[str]
    principals: list[str]
    actor: str
    trace_id: str | None
    related: list[dict[str, object]]
    body: str
    action_id: str
    status: str
    posted: bool


class CompiledImpact(Protocol):
    async def ainvoke(self, state: Any, config: dict[str, Any]) -> dict[str, Any]: ...


def build_impact_graph(deps: ImpactDeps, *, checkpointer: Any) -> CompiledImpact:
    """Compile the review. The checkpointer is required because approval pauses the graph."""
    builder = StateGraph(ImpactState)
    builder.add_node("gather", _limit(deps, _gather(deps)))
    builder.add_node("draft", _limit(deps, _draft))
    builder.add_node("propose", _limit(deps, _propose(deps)))
    builder.add_node("approve", _limit(deps, _approve(deps)))
    builder.add_edge(START, "gather")
    builder.add_edge("gather", "draft")
    builder.add_edge("draft", "propose")
    builder.add_edge("propose", "approve")
    compiled = builder.compile(checkpointer=checkpointer)
    return cast(CompiledImpact, compiled)


def _limit(deps: ImpactDeps, node: Any) -> Any:
    async def _run(state: ImpactState) -> dict[str, object]:
        try:
            result = await asyncio.wait_for(node(state), timeout=deps.timeout_seconds)
        except TimeoutError:
            return {"status": "failed", "posted": False}
        return cast(dict[str, object], result)

    return _run


def _gather(deps: ImpactDeps) -> Any:
    async def _run(state: ImpactState) -> dict[str, object]:
        principals = tuple(state.get("principals") or ())
        if not principals:
            return {"related": []}
        nodes = focus_nodes(
            str(state.get("owner")),
            str(state.get("repo")),
            int(state.get("pull_number") or 0),
            tuple(state.get("paths") or ()),
        )
        skip = frozenset((node.label.value, node.key) for node in nodes)
        found: list[GraphNeighbor] = []
        for node in nodes:
            found.extend(await deps.neighbours.read(node, principals))
            if len(found) >= 64:
                break
        related = rank_neighbours(found, skip=skip)
        return {"related": [item.model_dump(mode="json") for item in related]}

    return _run


async def _draft(state: ImpactState) -> dict[str, object]:
    if state.get("status") == "failed":
        return {}
    return {"body": render_comment(items_from_state(state.get("related")))}


def _propose(deps: ImpactDeps) -> Any:
    async def _run(state: ImpactState) -> dict[str, object]:
        if state.get("status") == "failed" or state.get("action_id"):
            return {}
        owner = str(state.get("owner"))
        repo = str(state.get("repo"))
        pull_number = int(state.get("pull_number") or 0)
        body = str(state.get("body") or "")
        action_id = await deps.gate.propose(
            org_id=uuid.UUID(str(state.get("org_id"))),
            target=comment_target(owner, repo, pull_number),
            payload=comment_payload(owner, repo, pull_number, body),
            actor=_actor(state.get("actor")),
            trace_id=_trace(state.get("trace_id")),
        )
        return {"action_id": str(action_id)}

    return _run


def _approve(deps: ImpactDeps) -> Any:
    async def _run(state: ImpactState) -> dict[str, object]:
        if state.get("status") == "failed":
            return {}
        raw_action = state.get("action_id")
        if not isinstance(raw_action, str):
            return {"status": "failed", "posted": False}
        action_id = uuid.UUID(raw_action)
        decision = interrupt({"action_id": str(action_id), "status": "pending_approval"})
        approved = isinstance(decision, dict) and decision.get("approved") is True
        actor = _actor(decision.get("actor") if isinstance(decision, dict) else None)
        if not approved:
            await deps.gate.reject(action_id, actor=actor)
            return {"status": "rejected", "posted": False}
        await deps.gate.approve(action_id, actor=actor)
        try:
            await deps.poster.post(
                owner=str(state.get("owner")),
                repo=str(state.get("repo")),
                pull_number=int(state.get("pull_number") or 0),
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


def _trace(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if not value.isascii() or len(value) > 64 or any(ord(char) < 32 for char in value):
        return None
    return value
