"""Extend v1.2 storage for versioned caching, retention, and tuning."""

from alembic import op

revision = "20261127_v12_seed_structure"
down_revision = "20261126_v12_routing"
branch_labels = None
depends_on = None

SEED_TABLES = ("document_types", "document_type_signals", "analysis_purposes", "analysis_schemas", "role_overlays",
               "legal_entities")


def upgrade():
    op.execute("""CREATE TABLE legal_entities (
        canonical text PRIMARY KEY, synonyms text[] NOT NULL DEFAULT '{}',
        related_purpose text REFERENCES analysis_purposes, related_type text REFERENCES document_types)""")
    op.execute("""CREATE TABLE document_type_relations (
        parent_type text REFERENCES document_types, child_type text REFERENCES document_types,
        relation_type text CHECK (relation_type IN ('attachment','supplement','related')),
        PRIMARY KEY (parent_type, child_type, relation_type))""")
    op.execute("""CREATE TABLE retention_policies (
        target_table text PRIMARY KEY, retain_days integer NOT NULL CHECK (retain_days > 0),
        action text NOT NULL CHECK (action IN ('delete','anonymize')))""")
    op.execute("""CREATE TABLE pattern_samples (
        content_hash text PRIMARY KEY, storage_ref text NOT NULL, is_anonymized boolean NOT NULL
            CHECK (is_anonymized), document_type_id text NOT NULL, purpose_code text NOT NULL,
        expected_risks text[] NOT NULL DEFAULT '{}')""")
    op.execute("""CREATE TABLE pattern_scan_runs (
        run_label text PRIMARY KEY, campaign text NOT NULL, git_commit text NOT NULL, seed_version text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now())""")
    op.execute("""CREATE TABLE pattern_scan_results (
        run_label text REFERENCES pattern_scan_runs ON DELETE CASCADE,
        content_hash text REFERENCES pattern_samples, pattern_code text, level text NOT NULL,
        hit boolean NOT NULL, expected boolean NOT NULL, PRIMARY KEY (run_label,content_hash,pattern_code))""")
    op.execute("""CREATE VIEW v_pattern_metrics AS SELECT run_label,pattern_code,level,
        count(*) FILTER (WHERE hit AND expected) AS true_positives,
        count(*) FILTER (WHERE hit AND NOT expected) AS false_positives,
        count(*) FILTER (WHERE NOT hit AND expected) AS false_negatives,
        (count(*) FILTER (WHERE hit AND expected))::numeric /
            nullif(count(*) FILTER (WHERE expected),0) AS recall,
        (count(*) FILTER (WHERE hit AND expected))::numeric /
            nullif(count(*) FILTER (WHERE hit),0) AS precision
        FROM pattern_scan_results GROUP BY run_label,pattern_code,level""")
    op.execute("""CREATE FUNCTION touch_v12_seed() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.updated_at = clock_timestamp(); RETURN NEW; END $$""")
    for table in SEED_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now()")
        op.execute(f"""CREATE TRIGGER touch_updated_at BEFORE UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION touch_v12_seed()""")
    op.execute("ALTER TABLE analysis_cache ADD COLUMN cache_level smallint NOT NULL DEFAULT 3 CHECK (cache_level BETWEEN 1 AND 3)")
    op.execute("ALTER TABLE analysis_cache ADD COLUMN seed_version text NOT NULL DEFAULT 'legacy'")
    op.execute("ALTER TABLE analysis_cache DROP CONSTRAINT analysis_cache_pkey")
    op.execute("ALTER TABLE analysis_cache ADD PRIMARY KEY (session_id,document_hash,purpose_code,role,cache_level)")
    op.execute("ALTER TABLE session_schema_state ADD COLUMN ignored_fields jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE session_schema_state ADD COLUMN refined_question text")
    op.execute("ALTER TABLE session_schema_state ADD COLUMN document_quality text NOT NULL DEFAULT 'high'")
    op.execute("ALTER TABLE clarify_events DROP CONSTRAINT clarify_events_session_id_fkey")
    op.execute("ALTER TABLE clarify_events DROP CONSTRAINT clarify_events_pkey")
    op.execute("ALTER TABLE clarify_events ALTER COLUMN session_id DROP NOT NULL")
    op.execute("ALTER TABLE clarify_events ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY")
    op.execute("ALTER TABLE clarify_events ADD COLUMN session_hash text")
    op.execute("ALTER TABLE clarify_events ADD CONSTRAINT uq_clarify_turn UNIQUE (session_id,turn_no)")
    op.execute("ALTER TABLE pipeline_metrics_events DROP CONSTRAINT pipeline_metrics_events_session_id_fkey")
    op.execute("ALTER TABLE pipeline_metrics_events ADD COLUMN session_hash text")
    op.execute("""CREATE OR REPLACE FUNCTION purge_expired_sessions() RETURNS bigint LANGUAGE plpgsql AS $$
        DECLARE expired uuid; removed bigint := 0;
        BEGIN
            FOR expired IN SELECT session_id FROM session_schema_state
                WHERE last_active_at <= now() - make_interval(days => coalesce(
                    (SELECT retain_days FROM retention_policies WHERE target_table='session_schema_state'),30))
                FOR UPDATE SKIP LOCKED
            LOOP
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
    raise RuntimeError("Restore the pre-upgrade backup to roll back this structural revision.")

