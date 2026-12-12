"""Index plans skip unchanged text and embed the rest."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Delete, Insert, Update

from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.ingestion.indexing import (
    IndexAction,
    IndexDocument,
    IndexPlan,
    PlannedChunk,
    StoredChunk,
    delete_chunks_statement,
    insert_chunks_statement,
    plan_index,
    prepare_index,
    update_acl_statement,
)

WHEN = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
WIDTH = EMBEDDING_DIMENSIONS
ACL = ("github:repo:acme/billing",)
TEXT = "Retry budget\n\nCap retries at three."


class ScriptedEmbedder:
    def __init__(self, width: int = WIDTH) -> None:
        self.width = width
        self.batches: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(list(texts))
        return [[0.1] * self.width for _text in texts]


def _document(
    *,
    stored: tuple[StoredChunk, ...] = (),
    deleted: bool = False,
    acl: tuple[str, ...] = ACL,
    body: str = "Cap retries at three.",
) -> IndexDocument:
    return IndexDocument(
        document_id=uuid4(),
        org_id=uuid4(),
        title="Retry budget",
        body=body,
        deleted=deleted,
        acl=acl,
        valid_at=WHEN,
        stored=stored,
    )


def test_a_new_document_is_replaced_and_a_match_is_skipped() -> None:
    assert plan_index(_document()) is IndexAction.REPLACE
    assert plan_index(_document(stored=(StoredChunk(0, TEXT, ACL, True),))) is IndexAction.SKIP
    moved = _document(stored=(StoredChunk(0, TEXT, ("slack:channel:C1",), True),))
    assert plan_index(moved) is IndexAction.UPDATE_ACL
    missing = _document(stored=(StoredChunk(0, TEXT, ACL, False),))
    assert plan_index(missing) is IndexAction.REPLACE


def test_a_deleted_document_drops_its_chunks() -> None:
    assert plan_index(_document(deleted=True)) is IndexAction.SKIP
    assert plan_index(_document(deleted=True, stored=(StoredChunk(0, "old", ACL, True),))) is (
        IndexAction.DELETE
    )


async def test_prepare_embeds_only_a_replacement() -> None:
    embedder = ScriptedEmbedder()
    plan = await prepare_index(_document(), embedder)
    assert plan.action is IndexAction.REPLACE
    assert plan.chunks[0].text == TEXT
    assert len(plan.chunks[0].embedding) == WIDTH
    assert embedder.batches == [[TEXT]]
    skipped = await prepare_index(_document(stored=(StoredChunk(0, TEXT, ACL, True),)), embedder)
    assert skipped.action is IndexAction.SKIP
    assert skipped.chunks == ()
    assert len(embedder.batches) == 1


async def test_a_short_embedding_is_rejected_without_the_source_text() -> None:
    with pytest.raises(ValueError, match="width") as exc_info:
        await prepare_index(_document(body="secret plan"), ScriptedEmbedder(width=3))
    assert "secret plan" not in str(exc_info.value)


def test_chunk_writes_do_not_assign_the_generated_column() -> None:
    document = _document()
    plan = IndexPlan(
        document.document_id,
        document.org_id,
        IndexAction.REPLACE,
        document.acl,
        (
            PlannedChunk(
                ordinal=0,
                text=TEXT,
                embedding=tuple([0.0] * WIDTH),
                acl=document.acl,
                valid_at=WHEN,
            ),
        ),
    )
    inserted = _sql(insert_chunks_statement(plan))
    assert "tsv" not in inserted
    assert "embedding" in inserted
    assert "chunks" in _sql_delete(delete_chunks_statement(document.document_id))
    assert "acl_principals" in _sql_update(update_acl_statement(document.document_id, ACL))


def _sql(statement: Insert) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))


def _sql_delete(statement: Delete) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))


def _sql_update(statement: Update) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))
