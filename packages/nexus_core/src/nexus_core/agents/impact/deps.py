"""Readers and posters the change-impact graph closes over. Principals stay on the request."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from nexus_core.graph.cypher import neighbourhood_statement
from nexus_core.graph.model import GraphNeighbor, GraphNode
from nexus_core.graph.store import GraphExecutor, read_neighbours


class NeighbourReader(Protocol):
    async def read(
        self,
        node: GraphNode,
        principals: tuple[str, ...],
    ) -> list[GraphNeighbor]: ...


class CommentPoster(Protocol):
    async def post(self, *, owner: str, repo: str, pull_number: int, body: str) -> None: ...


class ActionGate(Protocol):
    async def propose(
        self,
        *,
        org_id: uuid.UUID,
        target: str,
        payload: dict[str, object],
        actor: str,
        trace_id: str | None,
    ) -> uuid.UUID: ...

    async def reject(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def approve(self, action_id: uuid.UUID, *, actor: str) -> None: ...

    async def finish(self, action_id: uuid.UUID, *, ok: bool, actor: str) -> None: ...


@dataclass
class ImpactDeps:
    """One review. The poster is not called until a person approves."""

    neighbours: NeighbourReader
    gate: ActionGate
    poster: CommentPoster
    as_of: datetime
    timeout_seconds: float = 30


class GraphNeighbours:
    """Read a temporal neighbourhood. An empty principal list runs no query."""

    def __init__(self, executor: GraphExecutor, org_id: uuid.UUID, as_of: datetime) -> None:
        self._executor = executor
        self._org_id = org_id
        self._as_of = as_of

    async def read(self, node: GraphNode, principals: tuple[str, ...]) -> list[GraphNeighbor]:
        statement = neighbourhood_statement(
            org_id=self._org_id,
            node=node,
            as_of=self._as_of,
            principals=principals,
        )
        return await read_neighbours(self._executor, statement)


def principal_tuple(principals: Sequence[str]) -> tuple[str, ...]:
    return tuple(principals)
