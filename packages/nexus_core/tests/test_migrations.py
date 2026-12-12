"""The first migration enables pgvector and does not create tables."""

import configparser
import importlib.util
from pathlib import Path
from typing import Any

from nexus_core.db import escape_alembic_url

VERSIONS = (
    Path(__file__).resolve().parents[1] / "src" / "nexus_core" / "db" / "migrations" / "versions"
)


def _load_revision() -> Any:
    path = VERSIONS / "0001_vector.py"
    spec = importlib.util.spec_from_file_location("revision_0001_vector", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_percent_encoded_url_survives_configparser() -> None:
    url = "postgresql+asyncpg://nexus:p%40ss@localhost:5432/nexus"
    parser = configparser.ConfigParser()
    parser.add_section("alembic")
    parser.set("alembic", "sqlalchemy.url", escape_alembic_url(url))
    assert parser.get("alembic", "sqlalchemy.url") == url


def test_upgrade_creates_the_vector_extension() -> None:
    revision = _load_revision()
    statements: list[str] = []
    original = revision.op.execute
    revision.op.execute = statements.append
    try:
        revision.upgrade()
    finally:
        revision.op.execute = original
    assert revision.revision == "0001_vector"
    assert revision.down_revision is None
    assert statements == ["CREATE EXTENSION IF NOT EXISTS vector"]


def test_downgrade_drops_the_vector_extension() -> None:
    revision = _load_revision()
    statements: list[str] = []
    original = revision.op.execute
    revision.op.execute = statements.append
    try:
        revision.downgrade()
    finally:
        revision.op.execute = original
    assert statements == ["DROP EXTENSION IF EXISTS vector"]
