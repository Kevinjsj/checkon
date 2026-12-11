"""Map assistant turns to internal analysis ids without changing issue FKs."""

from alembic import op

revision = "20261130_w10_turn_analysis"
down_revision = "20261127_w10_verify_floor"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE assistant_turn_analyses (
        session_id uuid NOT NULL REFERENCES session_schema_state(session_id) ON DELETE CASCADE,
        turn_no integer NOT NULL CHECK (turn_no > 0),
        analysis_id bigint NOT NULL UNIQUE REFERENCES analyses(id) ON DELETE CASCADE,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (session_id, turn_no)
    )""")
    op.execute("""CREATE OR REPLACE FUNCTION purge_expired_sessions() RETURNS bigint LANGUAGE plpgsql AS $$
        DECLARE expired uuid; removed bigint := 0;
        BEGIN
            FOR expired IN SELECT session_id FROM session_schema_state
                WHERE last_active_at <= now() - make_interval(days => coalesce(
                    (SELECT retain_days FROM retention_policies WHERE target_table='session_schema_state'),30))
                FOR UPDATE SKIP LOCKED
            LOOP
                -- issue_matches, facts, feedback and crosschecks cascade from each internal analysis.
                DELETE FROM analyses WHERE id IN
                    (SELECT analysis_id FROM assistant_turn_analyses WHERE session_id = expired);
                UPDATE schema_history SET session_hash = encode(sha256(expired::text::bytea), 'hex'),
                    session_id = NULL, evidence = NULL, old_value = NULL, new_value = NULL, anonymized = true
                    WHERE session_id = expired;
                UPDATE clarify_events SET session_hash = encode(sha256(expired::text::bytea), 'hex'),
                    session_id = NULL WHERE session_id = expired;
                DELETE FROM session_schema_state WHERE session_id = expired;
                removed := removed + 1;
            END LOOP;
            UPDATE pipeline_metrics_events SET session_hash = encode(sha256(session_id::text::bytea), 'hex'),
                session_id = NULL WHERE session_id IS NOT NULL AND created_at <= now() - make_interval(days =>
                    coalesce((SELECT retain_days FROM retention_policies WHERE target_table='pipeline_metrics_events'),365));
            RETURN removed;
        END $$""")


def downgrade():
    raise RuntimeError("Restore the development backup to roll back session retention changes.")
