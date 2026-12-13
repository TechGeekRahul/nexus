"""Callers the ask graph uses. Principals are fixed for the request."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.config import Settings
from nexus_core.graph.cypher import neighbourhood_statement
from nexus_core.graph.model import GraphNeighbor, GraphNode, NodeLabel
from nexus_core.graph.store import GraphExecutor, read_neighbours
from nexus_core.llm.complete import (
    ASK_ANSWER_PROMPT,
    ASK_CLASSIFY_PROMPT,
    Completer,
    build_completer,
    load_prompt,
)
from nexus_core.llm.embeddings import Embedder
from nexus_core.llm.rerank import Reranker
from nexus_core.retrieval.decisions import DecisionHit, lookup_decisions
from nexus_core.retrieval.hybrid import RetrievedChunk
from nexus_core.retrieval.query import search

MAX_MODEL_CALLS = 4
NODE_TIMEOUT_SECONDS = 30.0


class Searcher(Protocol):
    async def search(self, *, query: str, as_of: datetime | None) -> list[RetrievedChunk]: ...


class DecisionSearcher(Protocol):
    async def lookup(self, *, query: str, as_of: datetime | None) -> list[DecisionHit]: ...


class GraphSearcher(Protocol):
    async def neighbours(
        self,
        *,
        label: str,
        key: str,
        as_of: datetime,
    ) -> list[GraphNeighbor]: ...


@dataclass(frozen=True)
class AskDeps:
    """Models and retrievers for one question. The ACL does not change mid-run."""

    fast: Completer
    smart: Completer
    classify_prompt: str
    answer_prompt: str
    search: Searcher
    decisions: DecisionSearcher
    graph: GraphSearcher
    timeout_seconds: float = NODE_TIMEOUT_SECONDS
    max_calls: int = MAX_MODEL_CALLS


def build_deps(
    settings: Settings,
    *,
    searcher: Searcher,
    decisions: DecisionSearcher,
    graph: GraphSearcher,
    fast: Completer | None = None,
    smart: Completer | None = None,
) -> AskDeps:
    """Use the fast and smart aliases unless a test passes its own completers."""
    return AskDeps(
        fast=build_completer(settings, tier="fast") if fast is None else fast,
        smart=build_completer(settings, tier="smart") if smart is None else smart,
        classify_prompt=load_prompt(ASK_CLASSIFY_PROMPT),
        answer_prompt=load_prompt(ASK_ANSWER_PROMPT),
        search=searcher,
        decisions=decisions,
        graph=graph,
    )


class BoundSearch:
    def __init__(
        self,
        session: AsyncSession,
        embedder: Embedder,
        reranker: Reranker,
        *,
        org_id: uuid.UUID,
        principals: Sequence[str],
    ) -> None:
        self._session = session
        self._embedder = embedder
        self._reranker = reranker
        self._org_id = org_id
        self._principals = principals

    async def search(self, *, query: str, as_of: datetime | None) -> list[RetrievedChunk]:
        return await search(
            self._session,
            self._embedder,
            self._reranker,
            org_id=self._org_id,
            query=query,
            principals=self._principals,
            as_of=as_of,
        )


class BoundDecisions:
    def __init__(
        self,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        principals: Sequence[str],
    ) -> None:
        self._session = session
        self._org_id = org_id
        self._principals = principals

    async def lookup(self, *, query: str, as_of: datetime | None) -> list[DecisionHit]:
        return await lookup_decisions(
            self._session,
            org_id=self._org_id,
            query=query,
            principals=self._principals,
            as_of=as_of,
        )


class BoundGraph:
    def __init__(
        self,
        executor: GraphExecutor,
        *,
        org_id: uuid.UUID,
        principals: Sequence[str],
    ) -> None:
        self._executor = executor
        self._org_id = org_id
        self._principals = tuple(principals)

    async def neighbours(
        self,
        *,
        label: str,
        key: str,
        as_of: datetime,
    ) -> list[GraphNeighbor]:
        try:
            node_label = NodeLabel(label)
        except ValueError:
            return []
        cleaned = key.strip()
        if not cleaned or len(cleaned) > 200:
            return []
        node = GraphNode(label=node_label, key=cleaned)
        statement = neighbourhood_statement(
            org_id=self._org_id,
            node=node,
            as_of=as_of,
            principals=self._principals,
        )
        return await read_neighbours(self._executor, statement)
