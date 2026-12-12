"""Document upsert statements and the content-change check."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Insert

from nexus_core.connectors import SourceDocument
from nexus_core.db.enums import DocumentKind
from nexus_core.ingestion import content_changed
from nexus_core.ingestion.store import cursor_upsert_statement, document_upsert_statement

WHEN = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _document(**overrides: object) -> SourceDocument:
    values: dict[str, object] = {
        "external_id": "issue:1",
        "kind": DocumentKind.ISSUE,
        "title": "Retry budget",
        "body": "Cap retries at three.",
        "created_at": WHEN,
        "updated_at": WHEN,
    }
    values.update(overrides)
    return SourceDocument.model_validate(values)


def test_content_change_follows_the_hash_and_deletion() -> None:
    document = _document()
    assert content_changed(None, None, document) is True
    assert content_changed(document.content_hash, None, document) is False
    assert content_changed("other", None, document) is True
    deleted = _document(deleted_at=WHEN)
    assert content_changed(document.content_hash, None, deleted) is True


def _sql(statement: Insert) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))


def test_document_upsert_uses_the_source_and_external_id() -> None:
    statement = document_upsert_statement(uuid4(), uuid4(), _document(), uuid4())
    compiled = _sql(statement)
    assert "ON CONFLICT" in compiled
    assert "uq_documents_source_external" in compiled


def test_cursor_upsert_uses_the_stream_key() -> None:
    statement = cursor_upsert_statement(uuid4(), uuid4(), "issues", "2026-03-01T12:00:00Z")
    compiled = _sql(statement)
    assert "ON CONFLICT" in compiled
    assert "sync_cursors" in compiled
