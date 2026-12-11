"""Process-wide clients for Postgres, Neo4j, and Redis."""

from dataclasses import dataclass

from neo4j import AsyncDriver, AsyncGraphDatabase
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from nexus_core.config import Settings


def create_engine(database_url: str) -> AsyncEngine:
    """Create an async engine. The pool connects on first use."""
    return create_async_engine(database_url, pool_pre_ping=True, connect_args={"timeout": 3})


@dataclass(slots=True)
class Resources:
    engine: AsyncEngine
    neo4j: AsyncDriver
    redis: Redis

    @classmethod
    def open(cls, settings: Settings) -> "Resources":
        return cls(
            engine=create_engine(settings.database_url),
            neo4j=AsyncGraphDatabase.driver(
                settings.neo4j_uri,
                auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
                connection_timeout=3,
            ),
            redis=Redis.from_url(settings.redis_url, socket_connect_timeout=3),
        )

    async def close(self) -> None:
        await self.redis.aclose()
        await self.neo4j.close()
        await self.engine.dispose()
