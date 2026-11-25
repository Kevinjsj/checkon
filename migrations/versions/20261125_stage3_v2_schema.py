"""stage 3 schema additions per v2.0

Revision ID: 20261125_stage3_v2_schema
Revises: 20261125_add_ingest_run_id
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261125_stage3_v2_schema"
down_revision = "20261125_add_ingest_run_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_runs", sa.Column("current_step", sa.String(length=64), nullable=True))
    op.add_column("analysis_runs", sa.Column("model_name", sa.String(length=100), nullable=True))
    op.add_column("analysis_runs", sa.Column("state", postgresql.JSONB(), nullable=True))

    op.add_column("findings", sa.Column("details", postgresql.JSONB(), nullable=True))

    op.add_column("citations", sa.Column("quote", sa.Text(), nullable=True))
    op.add_column(
        "citations",
        sa.Column("verification_status", sa.String(length=16), nullable=False, server_default="pending"),
    )
    op.create_check_constraint(
        "ck_citations_verification_status",
        "citations",
        "verification_status IN ('pending', 'verified', 'ambiguous', 'rejected')",
    )

    op.execute(
        "ALTER TABLE search_chunks ADD COLUMN IF NOT EXISTS tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED;"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_search_chunks_tsv ON search_chunks USING gin (tsv);"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_search_chunks_tsv;")
    op.drop_column("search_chunks", "tsv")

    op.drop_constraint("ck_citations_verification_status", "citations", type_="check")
    op.drop_column("citations", "verification_status")
    op.drop_column("citations", "quote")

    op.drop_column("findings", "details")

    op.drop_column("analysis_runs", "state")
    op.drop_column("analysis_runs", "model_name")
    op.drop_column("analysis_runs", "current_step")
