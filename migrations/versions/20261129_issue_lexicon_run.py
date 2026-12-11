"""Track derived terminology rows for run-scoped rollback."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "20261129_issue_lexicon_run"
down_revision = "20261129_issue_domain_map"
branch_labels = None
depends_on = None
TABLES = ("law_aliases", "object_lexicon", "object_synonyms")


def upgrade():
    for table in TABLES:
        op.add_column(table, sa.Column("ingest_run_id", UUID(as_uuid=True)))
        op.create_index(f"ix_{table}_ingest_run", table, ["ingest_run_id"])


def downgrade():
    for table in reversed(TABLES):
        op.drop_index(f"ix_{table}_ingest_run", table_name=table)
        op.drop_column(table, "ingest_run_id")
