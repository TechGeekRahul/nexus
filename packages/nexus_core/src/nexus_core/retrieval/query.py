"""Permission-filtered vector and full-text lookups."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.db.models import Chunk, Document
from nexus_core.llm.embeddings import Embedder
from nexus_core.llm.rerank import Reranker
from nexus_core.retrieval.hybrid import (
    Candidate,
    RetrievedChunk,
    fuse_candidates,
    normalize_request,
    order_hits,
)

VECTOR_CANDIDATES = 40
TEXT_CANDIDATES = 40
DEFAULT_RESULT_LIMIT = 8


def vector_candidates_statement(
    *,
    limit: int = VECTOR_CANDIDATES,
    temporal: bool = False,
) -> Select[Any]:
    """Nearest chunks whose ACL overlaps the caller's principals."""
    distance = Chunk.embedding.cosine_distance(bindparam("query_embedding")).label("distance")
    statement = (
        select(
            Chunk.id,
            Chunk.document_id,
            Chunk.ordinal,
            Chunk.text_value,
            Document.url,
            Document.title,
            distance,
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(*_visible(temporal=temporal))
        .where(Chunk.embedding.is_not(None))
        .order_by(distance)
        .limit(limit)
    )
    return statement


def text_candidates_statement(
    *,
    limit: int = TEXT_CANDIDATES,
    temporal: bool = False,
) -> Select[Any]:
    """Full-text matches, ranked inside the same ACL filter."""
    tsquery = func.plainto_tsquery("english", bindparam("query_text"))
    rank = func.ts_rank(Chunk.tsv, tsquery).label("rank")
    return (
        select(
            Chunk.id,
            Chunk.document_id,
            Chunk.ordinal,
            Chunk.text_value,
            Document.url,
            Document.title,
            rank,
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(*_visible(temporal=temporal))
        .where(Chunk.tsv.op("@@")(tsquery))
        .order_by(rank.desc())
        .limit(limit)
    )


async def search(
    session: AsyncSession,
    embedder: Embedder,
    reranker: Reranker,
    *,
    org_id: uuid.UUID,
    query: str,
    principals: Sequence[str],
    limit: int = DEFAULT_RESULT_LIMIT,
    as_of: datetime | None = None,
) -> list[RetrievedChunk]:
    """Embed the query, fuse vector and full-text hits, then rerank."""
    request = normalize_request(query, principals)
    if request is None:
        return []
    cleaned, allowed = request
    vectors = await embedder.embed([cleaned])
    if len(vectors) != 1 or len(vectors[0]) != EMBEDDING_DIMENSIONS:
        raise ValueError("embedding width is invalid")
    shared: dict[str, object] = {"org_id": org_id, "principals": list(allowed)}
    temporal = as_of is not None
    if as_of is not None:
        shared["as_of"] = as_of
    vector_rows = (
        await session.execute(
            vector_candidates_statement(temporal=temporal),
            {**shared, "query_embedding": vectors[0]},
        )
    ).all()
    text_rows = (
        await session.execute(
            text_candidates_statement(temporal=temporal),
            {**shared, "query_text": cleaned},
        )
    ).all()
    fused = fuse_candidates(
        [candidate_from_row(tuple(row)) for row in vector_rows],
        [candidate_from_row(tuple(row)) for row in text_rows],
    )
    return await order_hits(cleaned, fused, reranker, limit=limit)


def candidate_from_row(row: Sequence[object]) -> Candidate:
    """Read the six identity columns shared by both candidate queries."""
    if len(row) < 6:
        raise RuntimeError("search row is invalid")
    chunk_id, document_id, ordinal, text, url, title = row[:6]
    if not isinstance(chunk_id, uuid.UUID) or not isinstance(document_id, uuid.UUID):
        raise RuntimeError("search row is invalid")
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or not isinstance(text, str):
        raise RuntimeError("search row is invalid")
    if url is not None and not isinstance(url, str):
        raise RuntimeError("search row is invalid")
    if title is not None and not isinstance(title, str):
        raise RuntimeError("search row is invalid")
    return Candidate(
        chunk_id=chunk_id,
        document_id=document_id,
        ordinal=ordinal,
        text=text,
        url=url,
        title=title,
    )


def _visible(*, temporal: bool = False) -> tuple[Any, ...]:
    filters: tuple[Any, ...] = (
        Document.deleted_at.is_(None),
        Chunk.org_id == bindparam("org_id"),
        Chunk.acl_principals.overlap(bindparam("principals")),
    )
    if not temporal:
        return filters
    return (*filters, Chunk.valid_at <= bindparam("as_of"))
