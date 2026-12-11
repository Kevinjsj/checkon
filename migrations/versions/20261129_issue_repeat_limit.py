"""Set the configurable PDF attribution repeat threshold."""
from alembic import op

revision = "20261129_issue_repeat_limit"
down_revision = "20261129_issue_lexicon_run"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""INSERT INTO engine_parameters(key,value_json,note)
    VALUES ('pdf_attribution_repeat_min','3'::jsonb,'Minimum identical attribution chunks per PDF')""")


def downgrade():
    op.execute("DELETE FROM engine_parameters WHERE key='pdf_attribution_repeat_min'")
