"""Create the v1.2 routing and session schema."""

from alembic import op

revision = "20261126_v12_routing"
down_revision = "20261125_stage5_finalization"
branch_labels = None
depends_on = None

DDL = (
    """CREATE TABLE document_types (
        code text PRIMARY KEY, name text NOT NULL, parent_code text REFERENCES document_types,
        default_role text NOT NULL DEFAULT 'both', opposite_role jsonb NOT NULL DEFAULT '{}',
        confidence_threshold real NOT NULL DEFAULT 0.15)""",
    """CREATE TABLE document_type_signals (
        document_type_id text REFERENCES document_types ON DELETE CASCADE,
        signal_type text CHECK (signal_type IN ('title','party','keyword','section')),
        signal_value text, weight real NOT NULL CHECK (weight > 0),
        PRIMARY KEY (document_type_id, signal_type, signal_value))""",
    """CREATE TABLE analysis_purposes (
        code text PRIMARY KEY, label text NOT NULL, keywords text[] NOT NULL DEFAULT '{}',
        fill_priority integer NOT NULL DEFAULT 0, domain_type_id text REFERENCES document_types)""",
    """CREATE TABLE analysis_schemas (
        document_type_id text REFERENCES document_types, purpose_code text REFERENCES analysis_purposes,
        required_sections jsonb NOT NULL DEFAULT '[]', optional_sections jsonb NOT NULL DEFAULT '[]',
        risk_patterns jsonb NOT NULL DEFAULT '[]', prompt_template text NOT NULL DEFAULT '',
        result_template jsonb NOT NULL DEFAULT '{}', question_reusable boolean NOT NULL DEFAULT false,
        question_mode_note text NOT NULL DEFAULT '', PRIMARY KEY (document_type_id, purpose_code))""",
    """CREATE TABLE role_overlays (
        document_type_id text, purpose_code text, role text,
        extra_risk_patterns jsonb NOT NULL DEFAULT '[]', extra_prompt text NOT NULL DEFAULT '',
        PRIMARY KEY (document_type_id, purpose_code, role),
        FOREIGN KEY (document_type_id, purpose_code) REFERENCES analysis_schemas ON DELETE CASCADE)""",
    """CREATE TABLE session_schema_state (
        session_id uuid PRIMARY KEY, purpose_code text REFERENCES analysis_purposes, role text,
        document_type_id text REFERENCES document_types, document_hash text, document_text text,
        document_evidence jsonb, question text, keywords jsonb NOT NULL DEFAULT '[]',
        recent_turns jsonb NOT NULL DEFAULT '[]',
        filled_by jsonb NOT NULL DEFAULT '{}', asked_fields jsonb NOT NULL DEFAULT '[]',
        turn_no integer NOT NULL DEFAULT 0, last_active_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE schema_history (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, session_id uuid, session_hash text,
        field_name text NOT NULL, old_value text, new_value text, filled_by text NOT NULL, evidence text,
        anonymized boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE routing_decisions (
        session_id uuid REFERENCES session_schema_state ON DELETE CASCADE, turn_no integer,
        predicted_type text, predicted_purpose text, predicted_role text, confidence real,
        evidence jsonb, fallback_level integer NOT NULL CHECK (fallback_level BETWEEN 0 AND 3),
        refiner_retries integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (session_id, turn_no))""",
    """CREATE TABLE clarify_policies (
        field_name text PRIMARY KEY, fill_priority text NOT NULL, priority_order integer NOT NULL,
        fallback_value text)""",
    """CREATE TABLE clarify_events (
        session_id uuid REFERENCES session_schema_state ON DELETE CASCADE, turn_no integer,
        fields text[] NOT NULL, answer_type text,
        created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (session_id, turn_no))""",
    """CREATE TABLE analysis_cache (
        session_id uuid REFERENCES session_schema_state ON DELETE CASCADE, document_hash text,
        purpose_code text, role text, result jsonb NOT NULL, version_no integer NOT NULL DEFAULT 1,
        expires_at timestamptz NOT NULL,
        PRIMARY KEY (session_id, document_hash, purpose_code, role))""",
    """CREATE TABLE pipeline_metrics_events (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        session_id uuid REFERENCES session_schema_state ON DELETE CASCADE,
        event_type text NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE VIEW v_question_schema_resolver AS
        SELECT s.* FROM analysis_schemas s JOIN analysis_purposes p
        ON p.code = s.purpose_code AND p.domain_type_id = s.document_type_id
        WHERE s.question_reusable""",
    """CREATE VIEW v_metric_fallback_rate AS
        SELECT created_at::date AS day, count(*) AS turns,
        avg((fallback_level > 0)::int) AS fallback_rate,
        avg((refiner_retries > 0)::int) AS retry_rate FROM routing_decisions GROUP BY 1""",
    """CREATE VIEW v_metric_clarify AS
        SELECT created_at::date AS day, unnest(fields) AS field_name, count(*) AS cards,
        avg((coalesce(answer_type, 'ignored') <> 'ignored')::int) AS answer_rate,
        avg((coalesce(answer_type, 'ignored') = 'dontknow')::int) AS dontknow_rate
        FROM clarify_events GROUP BY 1, 2""",
    """CREATE VIEW v_metric_role_change AS
        SELECT created_at::date AS day, count(*) AS changes FROM pipeline_metrics_events
        WHERE event_type = 'role_changed' GROUP BY 1""",
    """CREATE FUNCTION purge_expired_sessions() RETURNS bigint LANGUAGE plpgsql AS $$
        DECLARE expired uuid; removed bigint := 0;
        BEGIN
            FOR expired IN SELECT session_id FROM session_schema_state
                WHERE last_active_at <= now() - interval '30 days' FOR UPDATE SKIP LOCKED
            LOOP
                UPDATE schema_history SET session_hash = encode(sha256(session_id::text::bytea), 'hex'),
                    session_id = NULL, evidence = NULL, old_value = NULL, new_value = NULL, anonymized = true
                    WHERE session_id = expired;
                DELETE FROM session_schema_state WHERE session_id = expired;
                removed := removed + 1;
            END LOOP;
            RETURN removed;
        END $$""",
)


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)
    op.execute("""INSERT INTO document_types (code, name) VALUES
        ('common','일반'), ('contract','계약')""")
    op.execute("""INSERT INTO document_types (code,name,parent_code,opposite_role) VALUES
        ('lease','임대차','contract','{"tenant":"landlord","landlord":"tenant"}'),
        ('employment','근로','contract','{"employee":"employer","employer":"employee"}'),
        ('loan','금전거래','contract','{"borrower":"lender","lender":"borrower"}')""")
    op.execute("""INSERT INTO document_type_signals VALUES
        ('lease','title','임대차',1), ('lease','keyword','보증금',1), ('lease','party','임차인',1),
        ('employment','title','근로계약',1), ('employment','keyword','퇴직금',1), ('employment','party','근로자',1),
        ('loan','title','차용증',1), ('loan','keyword','이자',1), ('loan','party','채무자',1)""")
    op.execute("""INSERT INTO analysis_purposes (code,label,keywords,domain_type_id) VALUES
        ('common_info','일반 정보','{}','common'),
        ('risk_review','위험 조항 확인',ARRAY['위험','불리','점검'],NULL),
        ('deposit_return','보증금 반환',ARRAY['보증금','반환'],'lease'),
        ('severance','퇴직금',ARRAY['퇴직금','퇴직급여'],'employment'),
        ('loan_repayment','채무 상환',ARRAY['상환','변제'],'loan')""")
    op.execute("""INSERT INTO analysis_schemas (document_type_id,purpose_code,question_reusable,question_mode_note)
        VALUES ('common','common_info',true,'문서가 없으면 일반적인 기준을 안내합니다.'),
        ('lease','deposit_return',true,'계약 기간과 반환 조건을 추가 확인하세요.'),
        ('employment','severance',true,'재직 기간과 근무 형태를 추가 확인하세요.'),
        ('loan','loan_repayment',true,'약정 이율과 상환 조건을 추가 확인하세요.')""")
    op.execute("""INSERT INTO clarify_policies VALUES
        ('purpose_code','critical',1,'common_info'), ('role','critical',2,'both'),
        ('document_type_id','quality',3,NULL)""")
    op.execute("""UPDATE analysis_schemas SET risk_patterns =
        '[{"regex":"보증금.{0,30}(포기|몰수)","label":"보증금 반환 제한","level":"review"}]'
        WHERE document_type_id='lease' AND purpose_code='deposit_return'""")
    op.execute("""INSERT INTO role_overlays
        (document_type_id,purpose_code,role,extra_risk_patterns,extra_prompt) VALUES
        ('lease','deposit_return','tenant',
         '[{"regex":"원상회복","label":"원상회복 및 보증금 공제 조건","level":"review"}]',
         '공제 조건과 증빙을 확인하세요.'),
        ('lease','deposit_return','landlord',
         '[{"regex":"인도|명도","label":"문서 인도 및 반환 시점","level":"review"}]',
         '목적물 인도 시점과 정산 내역을 확인하세요.')""")


def downgrade() -> None:
    op.execute("DROP FUNCTION purge_expired_sessions()")
    for view in ("v_metric_role_change", "v_metric_clarify", "v_metric_fallback_rate", "v_question_schema_resolver"):
        op.execute(f"DROP VIEW {view}")
    for table in (
        "pipeline_metrics_events", "analysis_cache", "clarify_events", "clarify_policies",
        "routing_decisions", "schema_history", "session_schema_state", "role_overlays",
        "analysis_schemas", "analysis_purposes", "document_type_signals", "document_types",
    ):
        op.drop_table(table)

