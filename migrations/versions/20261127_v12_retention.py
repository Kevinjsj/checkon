"""Register the five policies specified in the integrated design."""

from alembic import op

revision = "20261127_v12_retention"
down_revision = "20261127_v12_seed_structure"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""INSERT INTO retention_policies (target_table,retain_days,action) VALUES
        ('session_schema_state',30,'delete'), ('analysis_cache',30,'delete'),
        ('schema_history',30,'anonymize'), ('clarify_events',30,'anonymize'),
        ('pipeline_metrics_events',365,'anonymize')""")
    op.execute("""UPDATE analysis_purposes SET domain_type_id=NULL
        WHERE code='common_info' AND domain_type_id='common'""")


def downgrade():
    op.execute("""UPDATE analysis_purposes SET domain_type_id='common'
        WHERE code='common_info' AND domain_type_id IS NULL""")
    op.execute("""DELETE FROM retention_policies WHERE target_table IN
        ('session_schema_state','analysis_cache','schema_history','clarify_events','pipeline_metrics_events')""")

