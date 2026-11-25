"""add public_id, snapshot, withdrawn_at to analysis_finalizations for stage 5

Revision ID: 20261125_stage5_finalization
Revises: 20261125_stage4_input_data
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261125_stage5_finalization"
down_revision = "20261125_stage4_input_data"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "analysis_finalizations",
        sa.Column(
            "public_id",
            sa.Uuid(),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
    )
    op.create_unique_constraint(
        "uq_analysis_finalizations_public_id",
        "analysis_finalizations",
        ["public_id"],
    )
    op.add_column("analysis_finalizations", sa.Column("snapshot", postgresql.JSONB(), nullable=True))
    op.add_column(
        "analysis_finalizations",
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("analysis_finalizations", "withdrawn_at")
    op.drop_column("analysis_finalizations", "snapshot")
    op.drop_constraint("uq_analysis_finalizations_public_id", "analysis_finalizations", type_="unique")
    op.drop_column("analysis_finalizations", "public_id")
