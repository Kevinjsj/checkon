"""add input_data to analyses for stage 4

Revision ID: 20261125_stage4_input_data
Revises: 20261125_stage3_v2_schema
Create Date: 2026-11-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261125_stage4_input_data"
down_revision = "20261125_stage3_v2_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analyses", sa.Column("input_data", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("analyses", "input_data")
