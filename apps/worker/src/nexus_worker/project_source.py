"""Project one source's documents onto the temporal graph."""

import uuid
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.config import Settings
from nexus_core.db.models import Document, Identity, Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.graph import GraphSource, Neo4jGraph, constraint_statements, writes_for

log = structlog.get_logger()

PROJECT_BATCH = 20


async def project_source(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Write structural facts for every document of one source. The job is idempotent."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("source id is not a uuid") from None

    graph = Neo4jGraph.connect(settings)
    engine = create_db_engine(settings.database_url)
    projected = 0
    retracted = 0
    try:
        await graph.execute(constraint_statements())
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
                    await graph.execute(writes_for(document))
                    if document.deleted_at is not None:
                        retracted += 1
                    else:
                        projected += 1
                if len(documents) < PROJECT_BATCH:
                    break
                after = documents[-1].document_id
    finally:
        await graph.close()
        await engine.dispose()
    log.info(
        "project_finished",
        source_id=str(source_uuid),
        projected=projected,
        retracted=retracted,
    )
    return {"projected": projected, "retracted": retracted}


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


def identities_statement(identity_ids: list[uuid.UUID]) -> Select[Identity]:
    return select(Identity).where(Identity.id.in_(identity_ids))


async def _load_batch(
    session: AsyncSession,
    source_id: uuid.UUID,
    after: uuid.UUID | None,
) -> list[GraphSource]:
    documents = (
        await session.scalars(source_documents_statement(source_id, after, PROJECT_BATCH))
    ).all()
    identity_ids = [
        document.author_identity_id
        for document in documents
        if document.author_identity_id is not None
    ]
    identities: dict[uuid.UUID, Identity] = {}
    if identity_ids:
        rows = (await session.scalars(identities_statement(identity_ids))).all()
        identities = {row.id: row for row in rows}
    return [
        _graph_source(
            document,
            None
            if document.author_identity_id is None
            else identities.get(document.author_identity_id),
        )
        for document in documents
    ]


def _graph_source(document: Document, identity: Identity | None) -> GraphSource:
    return GraphSource(
        document_id=document.id,
        org_id=document.org_id,
        kind=document.kind,
        external_id=document.external_id,
        title=document.title,
        body=document.body,
        created_at=document.created_at,
        updated_at=document.updated_at,
        deleted_at=document.deleted_at,
        acl=tuple(document.acl_principals),
        metadata=_metadata(document.metadata_json),
        author_source=None if identity is None else identity.source,
        author_external_id=None if identity is None else identity.external_id,
        author_handle=None if identity is None else identity.handle,
    )


def _metadata(value: dict[str, Any]) -> dict[str, object]:
    return {key: item for key, item in value.items()}
