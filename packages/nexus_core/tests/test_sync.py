"""Sync commits a cursor after each document and keeps it when a later request fails."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest

from nexus_core.connectors import SourceAuthor, SourceDocument, SyncedDocument
from nexus_core.connectors.github.http import GithubRateLimitError
from nexus_core.db.enums import DocumentKind
from nexus_core.ingestion import run_sync

WHEN = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _synced(external_id: str, cursor: str) -> SyncedDocument:
    document = SourceDocument(
        external_id=external_id,
        kind=DocumentKind.ISSUE,
        title=external_id,
        body="body",
        created_at=WHEN,
        updated_at=WHEN,
        author=SourceAuthor(source="github", external_id="7", handle="ada"),
    )
    return SyncedDocument(document=document, cursor=cursor)


class MemoryStore:
    def __init__(self) -> None:
        self.documents: list[str] = []
        self.cursors: dict[str, str] = {}

    async def upsert(self, document: SourceDocument) -> bool:
        self.documents.append(document.external_id)
        return True

    async def save_cursor(self, stream: str, cursor: str) -> None:
        self.cursors[stream] = cursor


class RateLimitedConnector:
    def iter_stream(self, stream: str, cursor: str | None) -> AsyncIterator[SyncedDocument]:
        del stream, cursor

        async def generate() -> AsyncIterator[SyncedDocument]:
            yield _synced("issue:1", "2026-03-01T12:00:01Z")
            yield _synced("issue:2", "2026-03-01T12:00:02Z")
            raise GithubRateLimitError(30)

        return generate()


async def test_a_rate_limit_keeps_the_last_committed_cursor() -> None:
    store = MemoryStore()
    with pytest.raises(GithubRateLimitError):
        await run_sync(
            RateLimitedConnector(),
            store,
            streams=["issues"],
            cursors={"issues": None},
        )
    assert store.documents == ["issue:1", "issue:2"]
    assert store.cursors == {"issues": "2026-03-01T12:00:02Z"}
