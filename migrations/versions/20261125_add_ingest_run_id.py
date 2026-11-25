"""add ingest_run_id to legal_documents

Revision ID: 20261125_add_ingest_run_id
Revises: 0c96c3676512
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261125_add_ingest_run_id"
down_revision = "0c96c3676512"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "legal_documents",
        sa.Column("ingest_run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_legal_documents_ingest_run_id",
        "legal_documents",
        ["ingest_run_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_legal_documents_ingest_run_id", table_name="legal_documents")
    op.drop_column("legal_documents", "ingest_run_id")
