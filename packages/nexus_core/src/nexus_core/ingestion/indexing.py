"""Decide when a document needs new chunks, then write them."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Delete, Insert, Update

from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.db.models import Chunk
from nexus_core.ingestion.chunking import chunk_document
from nexus_core.llm.embeddings import Embedder


class IndexAction(StrEnum):
    SKIP = "skip"
    DELETE = "delete"
    UPDATE_ACL = "update_acl"
    REPLACE = "replace"


@dataclass(frozen=True)
class StoredChunk:
    ordinal: int
    text: str
    acl: tuple[str, ...]
    embedded: bool


@dataclass(frozen=True)
class IndexDocument:
    document_id: uuid.UUID
    org_id: uuid.UUID
    title: str | None
    body: str | None
    deleted: bool
    acl: tuple[str, ...]
    valid_at: datetime
    stored: tuple[StoredChunk, ...]


@dataclass(frozen=True)
class PlannedChunk:
    ordinal: int
    text: str
    embedding: tuple[float, ...]
    acl: tuple[str, ...]
    valid_at: datetime


@dataclass(frozen=True)
class IndexPlan:
    document_id: uuid.UUID
    org_id: uuid.UUID
    action: IndexAction
    acl: tuple[str, ...]
    chunks: tuple[PlannedChunk, ...]


def plan_index(document: IndexDocument) -> IndexAction:
    """Return the write to perform. Matching text keeps its existing embedding."""
    drafts = _drafts(document)
    if document.deleted or not drafts:
        return IndexAction.DELETE if document.stored else IndexAction.SKIP
    same_text = [(chunk.ordinal, chunk.text) for chunk in document.stored] == drafts
    embedded = all(chunk.embedded for chunk in document.stored)
    if same_text and embedded and _same_acl(document.stored, document.acl):
        return IndexAction.SKIP
    if same_text and embedded:
        return IndexAction.UPDATE_ACL
    return IndexAction.REPLACE


async def prepare_index(document: IndexDocument, embedder: Embedder) -> IndexPlan:
    """Embed only when the chunk text is new. Deleted documents drop their chunks."""
    action = plan_index(document)
    if action is not IndexAction.REPLACE:
        return IndexPlan(document.document_id, document.org_id, action, document.acl, ())
    drafts = _drafts(document)
    vectors = await embedder.embed([text for _, text in drafts])
    if len(vectors) != len(drafts):
        raise ValueError("embedding count does not match chunks")
    planned: list[PlannedChunk] = []
    for (ordinal, text), vector in zip(drafts, vectors, strict=True):
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(f"embedding width is {len(vector)}")
        planned.append(
            PlannedChunk(
                ordinal=ordinal,
                text=text,
                embedding=tuple(vector),
                acl=document.acl,
                valid_at=document.valid_at,
            )
        )
    return IndexPlan(document.document_id, document.org_id, action, document.acl, tuple(planned))


def delete_chunks_statement(document_id: uuid.UUID) -> Delete:
    return delete(Chunk).where(Chunk.document_id == document_id)


def update_acl_statement(document_id: uuid.UUID, acl: Sequence[str]) -> Update:
    return update(Chunk).where(Chunk.document_id == document_id).values(acl_principals=list(acl))


def insert_chunks_statement(plan: IndexPlan) -> Insert:
    rows = [
        {
            "org_id": plan.org_id,
            "document_id": plan.document_id,
            "ordinal": chunk.ordinal,
            "text_value": chunk.text,
            "embedding": list(chunk.embedding),
            "acl_principals": list(chunk.acl),
            "valid_at": chunk.valid_at,
        }
        for chunk in plan.chunks
    ]
    return pg_insert(Chunk).values(rows)


async def apply_index_plan(session: AsyncSession, plan: IndexPlan) -> None:
    """Write one plan. The caller commits."""
    if plan.action is IndexAction.SKIP:
        return
    if plan.action is IndexAction.UPDATE_ACL:
        await session.execute(update_acl_statement(plan.document_id, plan.acl))
        return
    await session.execute(delete_chunks_statement(plan.document_id))
    if plan.action is IndexAction.REPLACE and plan.chunks:
        await session.execute(insert_chunks_statement(plan))


def _drafts(document: IndexDocument) -> list[tuple[int, str]]:
    if document.deleted:
        return []
    parts = chunk_document(document.title, document.body)
    return [(ordinal, text) for ordinal, text in enumerate(parts)]


def _same_acl(stored: Sequence[StoredChunk], acl: Sequence[str]) -> bool:
    expected = set(acl)
    return all(set(chunk.acl) == expected for chunk in stored)
