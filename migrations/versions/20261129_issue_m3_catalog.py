"""Issue discovery M3: catalog."""

from alembic import op

revision = '20261129_issue_m3_catalog'
down_revision = '20261129_issue_m2_structure'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE issue_catalog (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_code varchar(64) NOT NULL,
  revision int NOT NULL DEFAULT 1,
  tier varchar(2) NOT NULL DEFAULT 'T2' CHECK (tier IN ('T1','T2')),
  title text NOT NULL, description text NOT NULL,
  domain_codes varchar(16)[] NOT NULL,
  severity smallint NOT NULL CHECK (severity BETWEEN 1 AND 3),
  deadline_kind varchar(12) NOT NULL DEFAULT 'none'
    CHECK (deadline_kind IN ('none','statutory','procedural','unknown')),
  expert_required boolean NOT NULL DEFAULT false,
  origin varchar(12) NOT NULL CHECK (origin IN ('law_rule','easylaw','prec','manual','crosscheck')),
  verification_path varchar(6) NOT NULL DEFAULT 'system' CHECK (verification_path IN ('system','user')),
  status varchar(14) NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','review','auto_verified','approved','retired')),
  verified_by text, verified_at timestamptz,
  approved_by text, approved_at timestamptz,
  auto_run_id uuid,
  pdf_dependent boolean NOT NULL DEFAULT false,   
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (issue_code, revision),
  CHECK (status <> 'approved' OR approved_by IS NOT NULL),
  CHECK (verified_by IS NULL OR verified_by LIKE 'system:%')
)""")
    op.execute("""CREATE TABLE issue_triggers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  group_no smallint NOT NULL,                       
  action_type varchar(24) NOT NULL REFERENCES fact_action_types(code),
  actor_role varchar(24), target_role varchar(24),
  object_lexicon_id bigint REFERENCES object_lexicon(id),
  object_term text,                                 
  polarity varchar(12) NOT NULL DEFAULT 'affirmed'
    CHECK (polarity IN ('affirmed','negated','hypothetical','asked')),
  value_operator varchar(8) CHECK (value_operator IN ('exists','eq','gte','lte','contains')),
  value_text text, value_num numeric, unit text,
  is_required boolean NOT NULL DEFAULT true
)""")
    op.execute("""CREATE TABLE issue_bases (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  basis_kind varchar(8) NOT NULL CHECK (basis_kind IN ('law','easylaw','prec')),
  segment_id bigint NOT NULL REFERENCES legal_segments(id),
  role varchar(10) NOT NULL CHECK (role IN ('primary','supporting')),
  quote_start int NOT NULL, quote_end int NOT NULL,
  CHECK (quote_end > quote_start)
)""")
    op.execute("""CREATE TABLE issue_questions (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  trigger_id bigint REFERENCES issue_triggers(id),
  question_text text NOT NULL, priority smallint NOT NULL DEFAULT 5
)""")
    op.execute("""CREATE TABLE issue_actions (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  seq smallint NOT NULL, action_text text NOT NULL, authority_text text, deadline_text text,
  basis_segment_id bigint NOT NULL REFERENCES legal_segments(id)
)""")
    op.execute("""CREATE TABLE catalog_candidates (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  origin varchar(12) NOT NULL, domain_codes varchar(16)[],
  source_segment_ids bigint[] NOT NULL, signal_tags text[],
  draft jsonb NOT NULL, validation jsonb,
  status varchar(10) NOT NULL DEFAULT 'new',
  extractor_version varchar(20) NOT NULL, ingest_run_id uuid
)""")
    op.execute("""CREATE TABLE issue_verification_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  check_code varchar(8) NOT NULL,                   
  result varchar(8) NOT NULL CHECK (result IN ('pass','fail','warn')),
  detail jsonb,
  verifier_version varchar(24) NOT NULL REFERENCES verifier_versions(version),
  created_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE TABLE issue_claims (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  claim_no smallint NOT NULL, claim_text text NOT NULL,
  segment_id bigint REFERENCES legal_segments(id), evidence_text text,
  verdict varchar(8) CHECK (verdict IN ('support','partial','reject')),
  verifier_version varchar(24) NOT NULL REFERENCES verifier_versions(version)
)""")
    op.execute("""CREATE TABLE issue_audits (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issue_id bigint NOT NULL REFERENCES issue_catalog(id),
  audit_run varchar(24) NOT NULL,
  verdict varchar(8) NOT NULL CHECK (verdict IN ('ok','fix','retire')),
  reason_code varchar(16),
  audited_by text NOT NULL, audited_at timestamptz NOT NULL DEFAULT now()
)""")


def downgrade():
    op.drop_table("issue_audits")
    op.drop_table("issue_claims")
    op.drop_table("issue_verification_log")
    op.drop_table("catalog_candidates")
    op.drop_table("issue_actions")
    op.drop_table("issue_questions")
    op.drop_table("issue_bases")
    op.drop_table("issue_triggers")
    op.drop_table("issue_catalog")
