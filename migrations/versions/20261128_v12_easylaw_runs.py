"""Keep per-run Easylaw activation history for non-destructive rollback."""

from migrations.v12_seed_source import execute

revision = "20261128_v12_easylaw_runs"
down_revision = "20261128_v12_legal_entities"
branch_labels = None
depends_on = None


def upgrade():
    execute("""CREATE TABLE easylaw_ingest_changes (
        run_id uuid NOT NULL, document_id bigint NOT NULL REFERENCES legal_documents ON DELETE CASCADE,
        was_new boolean NOT NULL, before_title text, before_metadata jsonb,
        PRIMARY KEY (run_id,document_id))""")


def downgrade():
    execute("DROP TABLE easylaw_ingest_changes")

