"""Record W10's proposed per-mutation calibration sample floor."""
from alembic import op

revision = "20261127_w10_verify_floor"
down_revision = "20261127_w10_api_only_easylaw"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""INSERT INTO engine_parameters(key,value_json,note)
        VALUES ('verifier_controls_min_per_mutation','30'::jsonb,
                'Proposed minimum calibration pairs per mutation; not a pass threshold')
        ON CONFLICT (key) DO NOTHING""")


def downgrade():
    op.execute("DELETE FROM engine_parameters WHERE key='verifier_controls_min_per_mutation'")
