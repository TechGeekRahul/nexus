"""The relational schema matches the tables the rest of NEXUS will use."""

from collections.abc import Sequence
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from pgvector.sqlalchemy import VECTOR
from sqlalchemy import CheckConstraint, UniqueConstraint

from nexus_core.db.constants import EMBEDDING_DIMENSIONS
from nexus_core.db.models import Base

ROOT = Path(__file__).resolve().parents[3]
EXPECTED_TABLES = {
    "actions",
    "audit_log",
    "chunks",
    "decision_evidence",
    "decision_participants",
    "decisions",
    "documents",
    "identities",
    "login_accounts",
    "orgs",
    "people",
    "sources",
    "sync_cursors",
}


def _column_names(table: str) -> set[str]:
    return {column.name for column in Base.metadata.tables[table].columns}


def _unique_sets(table: str) -> set[tuple[str, ...]]:
    found: set[tuple[str, ...]] = set()
    for constraint in Base.metadata.tables[table].constraints:
        if isinstance(constraint, UniqueConstraint):
            found.add(tuple(column.name for column in constraint.columns))
    return found


def test_metadata_lists_every_specified_table() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert "org_id" not in _column_names("orgs")
    for name in EXPECTED_TABLES - {"orgs"}:
        assert "org_id" in _column_names(name)


def test_documents_and_chunks_keep_their_identity_rules() -> None:
    assert ("source_id", "external_id") in _unique_sets("documents")
    assert ("org_id", "source", "external_id") in _unique_sets("identities")
    assert ("document_id", "ordinal") in _unique_sets("chunks")
    assert Base.metadata.tables["documents"].c.metadata.name == "metadata"
    embedding = Base.metadata.tables["chunks"].c.embedding.type
    assert isinstance(embedding, VECTOR)
    assert embedding.dim == EMBEDDING_DIMENSIONS
    index_names = {index.name for index in Base.metadata.tables["chunks"].indexes}
    assert index_names == {"ix_chunks_embedding", "ix_chunks_tsv", "ix_chunks_acl_principals"}


def test_decision_confidence_stays_between_zero_and_one() -> None:
    checks = [
        constraint.sqltext.text
        for constraint in Base.metadata.tables["decisions"].constraints
        if isinstance(constraint, CheckConstraint)
    ]
    assert any("confidence >= 0" in text and "confidence <= 1" in text for text in checks)


def test_offline_upgrade_creates_tables_and_protects_the_audit_log() -> None:
    config = Config(str(ROOT / "packages" / "nexus_core" / "alembic.ini"))
    buffer = StringIO()
    with redirect_stdout(buffer):
        command.upgrade(config, "head", sql=True)
    sql = buffer.getvalue()
    for name in EXPECTED_TABLES:
        assert f"CREATE TABLE {name}" in sql
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "vector_cosine_ops" in sql
    assert "USING gin" in sql
    assert "audit_log is append-only" in sql
    assert "VECTOR(768)" in sql or "vector(768)" in sql.lower()


def test_revision_chain_starts_at_the_extension() -> None:
    versions = (
        ROOT / "packages" / "nexus_core" / "src" / "nexus_core" / "db" / "migrations" / "versions"
    )
    chain: dict[str, str | Sequence[str] | None] = {}
    for path in versions.glob("*.py"):
        namespace: dict[str, object] = {}
        exec(path.read_text(encoding="utf-8"), namespace)
        revision = namespace["revision"]
        down = namespace["down_revision"]
        assert isinstance(revision, str)
        assert down is None or isinstance(down, str)
        chain[revision] = down
    assert chain["0001_vector"] is None
    assert chain["0002_schema"] == "0001_vector"
    assert chain["0003_login"] == "0002_schema"
