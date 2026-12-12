"""Idempotent document upserts and sync cursors."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import Insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.connectors.documents import SourceAuthor, SourceDocument
from nexus_core.db.models import Document, Identity, SyncCursor


def content_changed(
    existing_hash: str | None,
    existing_deleted_at: datetime | None,
    document: SourceDocument,
) -> bool:
    """Return whether the embedded text or the deletion state is different."""
    if existing_hash is None:
        return True
    return existing_hash != document.content_hash or existing_deleted_at != document.deleted_at


class PostgresDocumentStore:
    """Write source documents for one source. ``save_cursor`` commits the unit of work."""

    def __init__(self, session: AsyncSession, *, org_id: uuid.UUID, source_id: uuid.UUID) -> None:
        self._session = session
        self._org_id = org_id
        self._source_id = source_id

    async def upsert(self, document: SourceDocument) -> bool:
        """Insert or update one document. Return whether its embedded text changed."""
        author_id = None
        if document.author is not None:
            author_id = await self._upsert_identity(document.author)
        existing = (
            await self._session.execute(
                select(Document.content_hash, Document.deleted_at).where(
                    Document.source_id == self._source_id,
                    Document.external_id == document.external_id,
                )
            )
        ).one_or_none()
        changed = content_changed(
            None if existing is None else existing.content_hash,
            None if existing is None else existing.deleted_at,
            document,
        )
        statement = document_upsert_statement(
            self._org_id,
            self._source_id,
            document,
            author_id,
        )
        await self._session.execute(statement)
        return changed

    async def save_cursor(self, stream: str, cursor: str) -> None:
        statement = cursor_upsert_statement(self._org_id, self._source_id, stream, cursor)
        await self._session.execute(statement)
        await self._session.commit()

    async def _upsert_identity(self, author: SourceAuthor) -> uuid.UUID:
        inserted = pg_insert(Identity).values(
            org_id=self._org_id,
            source=author.source,
            external_id=author.external_id,
            handle=author.handle,
        )
        saved = inserted.on_conflict_do_update(
            constraint="uq_identities_source_external",
            set_={Identity.handle: func.coalesce(inserted.excluded.handle, Identity.handle)},
        ).returning(Identity.id)
        identity_id = (await self._session.execute(saved)).scalar_one()
        if not isinstance(identity_id, uuid.UUID):
            raise RuntimeError("identity upsert did not return an id")
        return identity_id


def document_upsert_statement(
    org_id: uuid.UUID,
    source_id: uuid.UUID,
    document: SourceDocument,
    author_id: uuid.UUID | None,
) -> Insert:
    values = {
        "org_id": org_id,
        "source_id": source_id,
        "external_id": document.external_id,
        "kind": document.kind,
        "title": document.title,
        "body": document.body,
        "url": document.url,
        "author_identity_id": author_id,
        "created_at": document.created_at,
        "updated_at": document.updated_at,
        "deleted_at": document.deleted_at,
        "content_hash": document.content_hash,
        "acl_principals": list(document.acl_principals),
        "metadata_json": document.metadata,
    }
    statement = pg_insert(Document).values(**values)
    return statement.on_conflict_do_update(
        constraint="uq_documents_source_external",
        set_={
            Document.kind: document.kind,
            Document.title: document.title,
            Document.body: document.body,
            Document.url: document.url,
            Document.author_identity_id: author_id,
            Document.updated_at: document.updated_at,
            Document.deleted_at: document.deleted_at,
            Document.content_hash: document.content_hash,
            Document.acl_principals: list(document.acl_principals),
            Document.metadata_json: document.metadata,
        },
    )


def cursor_upsert_statement(
    org_id: uuid.UUID,
    source_id: uuid.UUID,
    stream: str,
    cursor: str,
) -> Insert:
    statement = pg_insert(SyncCursor).values(
        source_id=source_id,
        stream=stream,
        org_id=org_id,
        cursor=cursor,
    )
    return statement.on_conflict_do_update(
        index_elements=[SyncCursor.source_id, SyncCursor.stream],
        set_={SyncCursor.cursor: cursor, SyncCursor.updated_at: func.now()},
    )
