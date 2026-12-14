"""Run a change-impact review until it needs approval, then resume that same thread."""

import uuid
from typing import Any

from langgraph.types import Command

from nexus_core.actions.targets import safe_github_repo
from nexus_core.agents.impact.deps import ImpactDeps
from nexus_core.agents.impact.graph import build_impact_graph
from nexus_core.agents.impact.schema import ChangeRequest, ChangeResult, ChangeStatus

_FINISHED: frozenset[str] = frozenset({"rejected", "executed", "failed"})


async def review_change(
    request: ChangeRequest,
    deps: ImpactDeps,
    *,
    checkpointer: Any,
    thread_id: str | None = None,
) -> ChangeResult:
    """Draft a comment and stop before it is posted."""
    if not safe_github_repo(request.owner, request.repo):
        raise ValueError("github pull request is invalid")
    thread = thread_id or str(uuid.uuid4())
    graph = build_impact_graph(deps, checkpointer=checkpointer)
    state = await graph.ainvoke(_initial(request), _config(thread))
    return _result(state, thread)


async def resume_change(
    deps: ImpactDeps,
    *,
    checkpointer: Any,
    thread_id: str,
    approved: bool,
    actor: str,
) -> ChangeResult:
    """Continue a paused review. The posted text is the drafted comment."""
    graph = build_impact_graph(deps, checkpointer=checkpointer)
    state = await graph.ainvoke(
        Command(resume={"approved": approved, "actor": actor}),
        _config(thread_id),
    )
    return _result(state, thread_id)


def _initial(request: ChangeRequest) -> dict[str, object]:
    return {
        "org_id": str(request.org_id),
        "owner": request.owner,
        "repo": request.repo,
        "pull_number": request.pull_number,
        "paths": list(request.paths),
        "principals": list(request.principals),
        "actor": request.actor,
        "trace_id": request.trace_id,
        "posted": False,
    }


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 12}


def _result(state: dict[str, Any], thread_id: str) -> ChangeResult:
    action_id = _action_id(state.get("action_id"))
    body = _body(state.get("body"))
    if state.get("__interrupt__"):
        return ChangeResult(
            status="pending_approval",
            action_id=action_id,
            thread_id=thread_id,
            body=body,
            posted=False,
        )
    status = state.get("status")
    if status not in _FINISHED:
        status = "failed"
    posted = status == "executed" and state.get("posted") is True
    return ChangeResult(
        status=_status(status),
        action_id=action_id,
        thread_id=thread_id,
        body=body,
        posted=posted,
    )


def _body(value: object) -> str:
    if isinstance(value, str):
        return value
    return ""


def _action_id(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _status(value: object) -> ChangeStatus:
    if value == "rejected" or value == "executed" or value == "failed":
        return value
    return "failed"
