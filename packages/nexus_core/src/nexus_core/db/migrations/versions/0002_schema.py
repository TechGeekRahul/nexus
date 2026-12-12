"""Create the relational schema.

Revision ID: 0002_schema
Revises: 0001_vector
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

from nexus_core.db.models import Base

revision: str = "0002_schema"
down_revision: str | Sequence[str] | None = "0001_vector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENUMS = (
    "action_status",
    "decision_status",
    "document_kind",
    "evidence_relation",
    "participant_role",
)


def upgrade() -> None:
    bind = op.get_bind()
    for table in Base.metadata.sorted_tables:
        table.create(bind)
    op.execute(
        """
        CREATE FUNCTION audit_log_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_log_no_mutation
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW
        EXECUTE FUNCTION audit_log_reject_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_mutation ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS audit_log_reject_mutation()")
    bind = op.get_bind()
    for table in reversed(Base.metadata.sorted_tables):
        table.drop(bind)
    for name in _ENUMS:
        op.execute(f"DROP TYPE IF EXISTS {name}")
