"""Chunk and embed the documents for one source."""

import uuid
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.config import Settings
from nexus_core.db.models import Chunk, Document, Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.ingestion.indexing import (
    IndexAction,
    IndexDocument,
    StoredChunk,
    apply_index_plan,
    prepare_index,
)
from nexus_core.llm import build_embedder

log = structlog.get_logger()

INDEX_BATCH = 20


async def index_source(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Embed documents whose text changed, and drop chunks for deleted documents."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("source id is not a uuid") from None

    embedder = build_embedder(settings)
    engine = create_db_engine(settings.database_url)
    indexed = 0
    skipped = 0
    deleted = 0
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            source = await session.get(Source, source_uuid)
            if source is None:
                raise RuntimeError("source was not found")
            after: uuid.UUID | None = None
            while True:
                documents = await _load_batch(session, source_uuid, after)
                if not documents:
                    break
                for document in documents:
                    plan = await prepare_index(document, embedder)
                    await apply_index_plan(session, plan)
                    await session.commit()
                    if plan.action is IndexAction.DELETE:
                        deleted += 1
                    elif plan.action is IndexAction.SKIP:
                        skipped += 1
                    else:
                        indexed += 1
                if len(documents) < INDEX_BATCH:
                    break
                after = documents[-1].document_id
    finally:
        await engine.dispose()
    log.info(
        "index_finished",
        source_id=str(source_uuid),
        indexed=indexed,
        skipped=skipped,
        deleted=deleted,
    )
    return {"indexed": indexed, "skipped": skipped, "deleted": deleted}


def source_documents_statement(
    source_id: uuid.UUID,
    after: uuid.UUID | None,
    limit: int,
) -> Select[Document]:
    statement = (
        select(Document).where(Document.source_id == source_id).order_by(Document.id).limit(limit)
    )
    if after is None:
        return statement
    return statement.where(Document.id > after)


def chunks_for_documents_statement(document_ids: list[uuid.UUID]) -> Select[Chunk]:
    return (
        select(Chunk)
        .where(Chunk.document_id.in_(document_ids))
        .order_by(Chunk.document_id, Chunk.ordinal)
    )


async def _load_batch(
    session: AsyncSession,
    source_id: uuid.UUID,
    after: uuid.UUID | None,
) -> list[IndexDocument]:
    rows = (await session.scalars(source_documents_statement(source_id, after, INDEX_BATCH))).all()
    if not rows:
        return []
    chunk_rows = (
        await session.scalars(chunks_for_documents_statement([row.id for row in rows]))
    ).all()
    grouped: dict[uuid.UUID, list[StoredChunk]] = {row.id: [] for row in rows}
    for chunk in chunk_rows:
        grouped[chunk.document_id].append(
            StoredChunk(
                ordinal=chunk.ordinal,
                text=chunk.text_value,
                acl=tuple(chunk.acl_principals),
                embedded=chunk.embedding is not None,
            )
        )
    return [
        IndexDocument(
            document_id=row.id,
            org_id=row.org_id,
            title=row.title,
            body=row.body,
            deleted=row.deleted_at is not None,
            acl=tuple(row.acl_principals),
            valid_at=row.updated_at,
            stored=tuple(grouped[row.id]),
        )
        for row in rows
    ]
