"""Ask graph: classify, retrieve, answer, and retry the retrieval once."""

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph

from nexus_core.agents.deps import AskDeps
from nexus_core.agents.ground import (
    evidence_block,
    grounded_answer,
    parse_time,
    parse_tools,
    plan_tools,
)
from nexus_core.agents.schema import (
    INSUFFICIENT,
    AnswerDraft,
    AskCitation,
    Evidence,
    QueryClass,
    ToolName,
)
from nexus_core.guardrails.fence import seal_markers
from nexus_core.retrieval.decisions import DecisionHit
from nexus_core.retrieval.hybrid import RetrievedChunk


class AskState(TypedDict, total=False):
    question: str
    as_of: str | None
    focus_label: str | None
    focus_key: str | None
    tools: list[str]
    broadened: bool
    evidence: list[dict[str, str | None]]
    hints: list[str]
    answer: str
    citations: list[dict[str, str | None]]
    grounded: bool
    calls: int
    done: bool


class CompiledAsk(Protocol):
    async def ainvoke(self, state: AskState, config: dict[str, Any]) -> AskState: ...


def build_ask_graph(deps: AskDeps, *, checkpointer: Any = None) -> CompiledAsk:
    """Compile the ask graph. A checkpointer stores the thread between turns."""
    builder = StateGraph(AskState)
    builder.add_node("classify", _limit(deps, _classify(deps)))
    builder.add_node("retrieve", _limit(deps, _retrieve(deps)))
    builder.add_node("answer", _limit(deps, _answer(deps)))
    builder.add_edge(START, "classify")
    builder.add_edge("classify", "retrieve")
    builder.add_edge("retrieve", "answer")
    builder.add_conditional_edges("answer", _route, {"retrieve": "retrieve", "done": END})
    compiled = builder.compile(checkpointer=checkpointer)
    return cast(CompiledAsk, compiled)


def _route(state: AskState) -> Literal["retrieve", "done"]:
    if state.get("done"):
        return "done"
    return "retrieve"


def _limit(deps: AskDeps, node: Any) -> Any:
    async def _run(state: AskState) -> dict[str, object]:
        try:
            result = await asyncio.wait_for(node(state), timeout=deps.timeout_seconds)
        except TimeoutError:
            return _stop()
        return cast(dict[str, object], result)

    return _run


def _classify(deps: AskDeps) -> Any:
    async def _run(state: AskState) -> dict[str, object]:
        if state.get("done"):
            return {}
        question = (state.get("question") or "").strip()
        if not question:
            return _stop()
        calls = int(state.get("calls") or 0)
        if calls >= deps.max_calls:
            return _stop()
        try:
            raw = await deps.fast.complete(
                system=deps.classify_prompt,
                user=seal_markers(question),
                response_model=QueryClass,
            )
        except ValueError:
            raw = None
        classified = raw if isinstance(raw, QueryClass) else None
        planned = plan_tools(classified, broadened=False)
        return {
            "calls": calls + 1,
            "tools": [tool.value for tool in planned.tools],
            "as_of": None if planned.as_of is None else planned.as_of.isoformat(),
            "focus_label": planned.focus_label,
            "focus_key": planned.focus_key,
            "broadened": bool(state.get("broadened")),
        }

    return _run


def _retrieve(deps: AskDeps) -> Any:
    async def _run(state: AskState) -> dict[str, object]:
        if state.get("done"):
            return {}
        broadened = bool(state.get("broadened"))
        classified = QueryClass(
            tools=parse_tools(state.get("tools")),
            as_of=None if broadened else parse_time(state.get("as_of")),
            focus_label=state.get("focus_label"),
            focus_key=state.get("focus_key"),
        )
        planned = plan_tools(classified, broadened=broadened)
        evidence, hints = await _collect(deps, state.get("question") or "", planned)
        return {
            "tools": [tool.value for tool in planned.tools],
            "as_of": None if planned.as_of is None else planned.as_of.isoformat(),
            "evidence": [_payload(item) for item in evidence],
            "hints": hints,
        }

    return _run


def _answer(deps: AskDeps) -> Any:
    async def _run(state: AskState) -> dict[str, object]:
        if state.get("done"):
            return {}
        evidence = [_evidence(item) for item in state.get("evidence") or []]
        if not evidence:
            if state.get("broadened"):
                return _stop()
            return {"broadened": True, "done": False, "grounded": False}
        calls = int(state.get("calls") or 0)
        if calls >= deps.max_calls:
            return _stop()
        block = evidence_block(evidence, state.get("hints") or [])
        question = seal_markers(state.get("question") or "")
        user = f"Question: {question}\n\n{block}"
        try:
            raw = await deps.smart.complete(
                system=deps.answer_prompt,
                user=user,
                response_model=AnswerDraft,
            )
        except ValueError:
            raw = None
        calls += 1
        built = grounded_answer(raw, evidence) if isinstance(raw, AnswerDraft) else None
        if built is not None:
            answer, citations = built
            return {
                "calls": calls,
                "answer": answer,
                "citations": [_citation(item) for item in citations],
                "grounded": True,
                "done": True,
            }
        if state.get("broadened"):
            stopped = _stop()
            stopped["calls"] = calls
            return stopped
        return {"calls": calls, "broadened": True, "done": False, "grounded": False}

    return _run


async def _collect(
    deps: AskDeps,
    question: str,
    planned: QueryClass,
) -> tuple[list[Evidence], list[str]]:
    evidence: list[Evidence] = []
    as_of = planned.as_of if ToolName.TEMPORAL_QUERY in planned.tools else None
    if ToolName.HYBRID_SEARCH in planned.tools or ToolName.TEMPORAL_QUERY in planned.tools:
        chunks = await deps.search.search(query=question, as_of=as_of)
        evidence.extend(_from_chunk(chunk) for chunk in chunks[:8])
    if ToolName.DECISION_LOOKUP in planned.tools:
        hits = await deps.decisions.lookup(query=question, as_of=as_of)
        evidence.extend(_from_decision(hit) for hit in hits[:8])
    hints: list[str] = []
    if planned.focus_label and planned.focus_key and ToolName.GRAPH_QUERY in planned.tools:
        when = planned.as_of or datetime.now(UTC)
        neighbors = await deps.graph.neighbours(
            label=planned.focus_label,
            key=planned.focus_key,
            as_of=when,
        )
        hints = [
            f"{item.edge_type} {'->' if item.outgoing else '<-'} {item.label} {item.key}"
            for item in neighbors[:8]
        ]
    return evidence, hints


def _from_chunk(chunk: RetrievedChunk) -> Evidence:
    return Evidence(
        source_id=str(chunk.chunk_id),
        kind="chunk",
        text=chunk.text,
        url=chunk.url,
        title=chunk.title,
    )


def _from_decision(hit: DecisionHit) -> Evidence:
    return Evidence(
        source_id=str(hit.decision_id),
        kind="decision",
        text=hit.quote,
        url=hit.url,
        title=hit.statement,
    )


def _payload(item: Evidence) -> dict[str, str | None]:
    return {
        "source_id": item.source_id,
        "kind": item.kind,
        "text": item.text,
        "url": item.url,
        "title": item.title,
    }


def _evidence(payload: object) -> Evidence:
    if not isinstance(payload, dict):
        raise ValueError("evidence is invalid")
    source_id = payload.get("source_id")
    kind = payload.get("kind")
    text = payload.get("text")
    url = payload.get("url")
    title = payload.get("title")
    if not isinstance(source_id, str) or not isinstance(kind, str) or not isinstance(text, str):
        raise ValueError("evidence is invalid")
    if url is not None and not isinstance(url, str):
        raise ValueError("evidence is invalid")
    if title is not None and not isinstance(title, str):
        raise ValueError("evidence is invalid")
    return Evidence(source_id=source_id, kind=kind, text=text, url=url, title=title)


def _citation(item: AskCitation) -> dict[str, str | None]:
    return {"source_id": item.source_id, "url": item.url, "quote": item.quote}


def _stop() -> dict[str, object]:
    return {
        "answer": INSUFFICIENT,
        "citations": [],
        "grounded": False,
        "done": True,
    }
