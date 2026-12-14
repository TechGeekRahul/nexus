"""Build an incident timeline, and hold a GitHub issue until a person approves it."""

import uuid
from typing import Any

from langgraph.types import Command

from nexus_core.actions.targets import issue_target
from nexus_core.agents.incident.deps import IncidentDeps
from nexus_core.agents.incident.report import (
    evidence_block,
    ground_hypotheses,
    render_report,
    search_text,
)
from nexus_core.agents.incident.schema import (
    GroundedHypothesis,
    HypothesisSet,
    IncidentRequest,
    IncidentResult,
    IncidentStatus,
)
from nexus_core.agents.incident.ticket import build_ticket_graph
from nexus_core.agents.schema import INSUFFICIENT
from nexus_core.retrieval.timeline import TimelineEvent


async def investigate(
    request: IncidentRequest,
    deps: IncidentDeps,
    *,
    checkpointer: Any = None,
    thread_id: str | None = None,
) -> IncidentResult:
    """Report the window. A ticket stays pending until the same thread is resumed."""
    report, events, hypotheses = await _compile(request, deps)
    result = IncidentResult(
        status="reported",
        report=report,
        event_count=len(events),
        hypothesis_count=len(hypotheses),
        posted=False,
    )
    if not request.owner or not hypotheses:
        return result
    if checkpointer is None:
        raise ValueError("ticket approval needs a checkpointer")
    thread = thread_id or str(uuid.uuid4())
    state = await build_ticket_graph(deps, checkpointer=checkpointer).ainvoke(
        {
            "org_id": str(request.org_id),
            "owner": request.owner,
            "repo": request.repo,
            "actor": request.actor,
            "body": report,
            "target": issue_target(
                request.owner,
                request.repo,
                request.start.isoformat(),
                request.end.isoformat(),
            ),
            "posted": False,
        },
        {"configurable": {"thread_id": thread}, "recursion_limit": 8},
    )
    return _ticket_result(state, result, thread)


async def resume_incident(
    deps: IncidentDeps,
    *,
    checkpointer: Any,
    thread_id: str,
    approved: bool,
    actor: str,
) -> IncidentResult:
    """Continue a paused ticket. The issue body is the stored report."""
    state = await build_ticket_graph(deps, checkpointer=checkpointer).ainvoke(
        Command(resume={"approved": approved, "actor": actor}),
        {"configurable": {"thread_id": thread_id}, "recursion_limit": 8},
    )
    report = _text(state.get("body"))
    return _ticket_result(
        state,
        IncidentResult(
            status="reported",
            report=report,
            event_count=0,
            hypothesis_count=0,
            posted=False,
        ),
        thread_id,
    )


async def _compile(
    request: IncidentRequest,
    deps: IncidentDeps,
) -> tuple[str, list[TimelineEvent], tuple[GroundedHypothesis, ...]]:
    allowed = tuple(dict.fromkeys(item.strip() for item in request.principals if item.strip()))
    if not allowed:
        return INSUFFICIENT, [], ()
    events = await deps.reader.load(
        org_id=request.org_id,
        principals=allowed,
        start=request.start,
        end=request.end,
        keyword=search_text(request.keyword, request.service),
    )
    if not events:
        return INSUFFICIENT, [], ()
    try:
        draft = await deps.smart.complete(
            system=deps.prompt,
            user=evidence_block(events),
            response_model=HypothesisSet,
        )
    except ValueError:
        draft = HypothesisSet()
    if not isinstance(draft, HypothesisSet):
        draft = HypothesisSet()
    hypotheses = ground_hypotheses(draft, events)
    return render_report(events, hypotheses), events, hypotheses


def _ticket_result(state: dict[str, Any], base: IncidentResult, thread_id: str) -> IncidentResult:
    action_id = _action_id(state.get("action_id"))
    report = _text(state.get("body")) or base.report
    if state.get("__interrupt__"):
        return base.model_copy(
            update={
                "status": "pending_approval",
                "report": report,
                "action_id": action_id,
                "thread_id": thread_id,
                "posted": False,
            }
        )
    status = _finished(state.get("status"))
    posted = status == "executed" and state.get("posted") is True
    return base.model_copy(
        update={
            "status": status,
            "report": report,
            "action_id": action_id,
            "thread_id": thread_id,
            "posted": posted,
        }
    )


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    return ""


def _finished(value: object) -> IncidentStatus:
    if value == "rejected" or value == "executed" or value == "failed":
        return value
    return "failed"


def _action_id(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None
