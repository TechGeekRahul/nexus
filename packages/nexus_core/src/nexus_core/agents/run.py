"""Run one ask. The checkpointer records the thread; it does not widen the ACL."""

import uuid
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from nexus_core.agents.deps import AskDeps
from nexus_core.agents.graph import AskState, build_ask_graph
from nexus_core.agents.schema import INSUFFICIENT, AskCitation, AskResult


async def ask(
    question: str,
    deps: AskDeps,
    *,
    checkpointer: Any = None,
    thread_id: str | None = None,
) -> AskResult:
    """Answer from retrieved evidence, or say when the evidence is not enough."""
    saver = InMemorySaver() if checkpointer is None else checkpointer
    graph = build_ask_graph(deps, checkpointer=saver)
    state = await graph.ainvoke(
        _initial(question),
        {
            "configurable": {"thread_id": thread_id or str(uuid.uuid4())},
            "recursion_limit": 10,
        },
    )
    return _result(state)


def _initial(question: str) -> AskState:
    return {
        "question": question,
        "calls": 0,
        "broadened": False,
        "done": False,
        "evidence": [],
        "hints": [],
        "citations": [],
        "answer": "",
        "grounded": False,
    }


def _result(state: AskState) -> AskResult:
    answer = state.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        answer = INSUFFICIENT
    if answer == INSUFFICIENT:
        return AskResult(answer=INSUFFICIENT, citations=())
    return AskResult(answer=answer, citations=_citations(state.get("citations")))


def _citations(value: object) -> tuple[AskCitation, ...]:
    if not isinstance(value, list):
        return ()
    found: list[AskCitation] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        source_id = item.get("source_id")
        quote = item.get("quote")
        url = item.get("url")
        if not isinstance(source_id, str) or not isinstance(quote, str):
            continue
        if url is not None and not isinstance(url, str):
            continue
        found.append(AskCitation(source_id=source_id, url=url, quote=quote))
    return tuple(found)
