"""Expose law versions eligible for event-date lookup."""
from alembic import op

revision = "20261129_issue_dated_law"
down_revision = "20261129_issue_seeds"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE VIEW v_issue_dated_law_versions AS
        SELECT v.id, v.document_id, v.effective_date, v.promulgated_date
        FROM legal_versions v JOIN legal_documents d ON d.id=v.document_id
        WHERE d.source_type='law' AND v.effective_date IS NOT NULL
          AND v.effective_date <> DATE '9999-01-01'""")


def downgrade():
    op.execute("DROP VIEW v_issue_dated_law_versions")
