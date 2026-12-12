"""Persist a connector stream, committing the cursor after each document."""

import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.connectors.documents import SourceDocument, SyncedDocument
from nexus_core.db.models import SyncCursor


class StreamConnector(Protocol):
    def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]: ...


class DocumentStore(Protocol):
    async def upsert(self, document: SourceDocument) -> bool: ...

    async def save_cursor(self, stream: str, cursor: str) -> None: ...


@dataclass(frozen=True)
class SyncResult:
    saved: int
    content_changed: int


async def load_cursors(session: AsyncSession, source_id: uuid.UUID) -> dict[str, str]:
    rows = await session.execute(
        select(SyncCursor.stream, SyncCursor.cursor).where(SyncCursor.source_id == source_id)
    )
    return {stream: cursor for stream, cursor in rows.all()}


async def run_sync(
    connector: StreamConnector,
    store: DocumentStore,
    *,
    streams: Sequence[str],
    cursors: Mapping[str, str | None],
) -> SyncResult:
    """Upsert each document and commit its cursor before asking for the next one."""
    saved = 0
    changed = 0
    for stream in streams:
        async for synced in connector.iter_stream(stream, cursors.get(stream)):
            if await store.upsert(synced.document):
                changed += 1
            await store.save_cursor(stream, synced.cursor)
            saved += 1
    return SyncResult(saved=saved, content_changed=changed)
