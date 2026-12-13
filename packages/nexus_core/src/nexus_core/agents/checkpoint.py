"""Postgres checkpoints for ask threads. The saver uses psycopg, not asyncpg."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


def checkpointer_url(database_url: str) -> str:
    """Rewrite the SQLAlchemy URL into the URL the Postgres checkpointer expects."""
    prefix = "postgresql+asyncpg://"
    if database_url.startswith(prefix):
        return "postgresql://" + database_url.removeprefix(prefix)
    if database_url.startswith("postgresql://"):
        return database_url
    raise ValueError("database url is not postgres")


@asynccontextmanager
async def open_checkpointer(database_url: str) -> AsyncIterator[Any]:
    """Open the async Postgres saver and create its tables if they are missing."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with AsyncPostgresSaver.from_conn_string(checkpointer_url(database_url)) as saver:
        await saver.setup()
        yield saver
