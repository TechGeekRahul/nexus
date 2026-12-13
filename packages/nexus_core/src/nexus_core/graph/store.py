"""Write and read the temporal graph through the official Neo4j driver."""

from collections.abc import Sequence
from typing import Any, Protocol, cast

from neo4j import AsyncDriver, AsyncGraphDatabase, AsyncManagedTransaction

from nexus_core.config import Settings
from nexus_core.graph.cypher import neighbors_from_rows
from nexus_core.graph.model import GraphNeighbor, GraphWrite


class GraphExecutor(Protocol):
    async def execute(self, statements: Sequence[GraphWrite]) -> None: ...

    async def read(self, statement: GraphWrite) -> list[dict[str, object]]: ...


class Neo4jGraph:
    """One driver. Each document is one write transaction."""

    def __init__(self, driver: AsyncDriver) -> None:
        self._driver = driver

    @classmethod
    def connect(cls, settings: Settings) -> "Neo4jGraph":
        driver = AsyncGraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
            connection_timeout=3,
        )
        return cls(driver)

    async def close(self) -> None:
        await self._driver.close()

    async def execute(self, statements: Sequence[GraphWrite]) -> None:
        if not statements:
            return
        async with self._driver.session() as session:
            await session.execute_write(_run_writes, list(statements))

    async def read(self, statement: GraphWrite) -> list[dict[str, object]]:
        async with self._driver.session() as session:
            result = await session.run(statement.cypher, _parameters(statement.parameters))
            return [record.data() async for record in result]


async def read_neighbours(
    executor: GraphExecutor,
    statement: GraphWrite | None,
) -> list[GraphNeighbor]:
    """Run a neighbourhood query. No principals means no query and no rows."""
    if statement is None:
        return []
    return neighbors_from_rows(await executor.read(statement))


async def _run_writes(tx: AsyncManagedTransaction, statements: list[GraphWrite]) -> None:
    for statement in statements:
        result = await tx.run(statement.cypher, _parameters(statement.parameters))
        await result.consume()


def _parameters(values: dict[str, object]) -> dict[str, Any]:
    return cast(dict[str, Any], values)
