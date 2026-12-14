"""Add login accounts for databases that already applied the schema revision.

A new database creates this table inside 0002, because that revision builds
every current model. This revision creates it only when it is missing.

Revision ID: 0003_login
Revises: 0002_schema
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from nexus_core.db.models.login import LoginAccount

revision: str = "0003_login"
down_revision: str | Sequence[str] | None = "0002_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    ddl = str(CreateTable(LoginAccount.__table__).compile(dialect=dialect))  # type: ignore[arg-type]
    op.execute(ddl.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))


def downgrade() -> None:
    """The schema revision drops every table that exists when it runs."""
