"""Issue discovery M1: policy."""

from alembic import op

revision = '20261129_issue_m1_policy'
down_revision = '20261128_v12_easylaw_runs'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE legal_domains (
  code        varchar(16) PRIMARY KEY,
  name        text NOT NULL,
  parent_code varchar(16) REFERENCES legal_domains(code),
  is_active   boolean NOT NULL DEFAULT true
)""")
    op.execute("""CREATE TABLE domain_mappings (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  map_kind    varchar(20) NOT NULL
              CHECK (map_kind IN ('prec_case_type','law_title','law_department','easylaw_major','manual')),
  key_text    text NOT NULL,
  domain_code varchar(16) NOT NULL REFERENCES legal_domains(code),
  priority    smallint NOT NULL DEFAULT 5,
  UNIQUE (map_kind, key_text, domain_code)
)""")
    op.execute("""CREATE TABLE court_name_map (
  raw_name  text PRIMARY KEY,
  name_norm text NOT NULL,
  tier      varchar(14) NOT NULL
            CHECK (tier IN ('supreme','high','district','family','administrative','patent','military','other'))
)""")
    op.execute("""CREATE TABLE law_aliases (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  law_document_id bigint NOT NULL REFERENCES legal_documents(id),
  alias           text NOT NULL,
  alias_type      varchar(16) NOT NULL CHECK (alias_type IN ('abbreviation','former_name','spacing_variant')),
  source          varchar(20) NOT NULL,
  is_active       boolean NOT NULL DEFAULT true,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (alias, law_document_id)
)""")
    op.execute("""CREATE TABLE source_policy (
  source_type text NOT NULL,
  collection_method varchar(6) NOT NULL DEFAULT '',
  enabled_for_service boolean NOT NULL DEFAULT true,
  notice_text text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source_type, collection_method)
)""")
    op.execute("""CREATE TABLE coverage_profile (
  source_type text PRIMARY KEY,
  as_of_date date,
  known_gaps text[] NOT NULL DEFAULT '{}',
  display_text text NOT NULL,
  content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft','confirmed')),
  confirmed_by text, confirmed_at timestamptz
)""")
    op.execute("""CREATE TABLE feature_flags (
  key varchar(40) PRIMARY KEY, enabled boolean NOT NULL DEFAULT false,
  note text, updated_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE TABLE engine_parameters (
  key varchar(64) PRIMARY KEY, value_json jsonb NOT NULL, note text,
  updated_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE TABLE domain_policies (
  domain_code varchar(16) PRIMARY KEY REFERENCES legal_domains(code),
  forbid_outcome_prediction boolean NOT NULL DEFAULT true,
  forbid_amount_calc        boolean NOT NULL DEFAULT false,
  require_basis_date        boolean NOT NULL DEFAULT true,
  force_expert_link         boolean NOT NULL DEFAULT false,
  is_sensitive              boolean NOT NULL DEFAULT false,
  retention_days            int,
  banned_phrases            text[] NOT NULL DEFAULT '{}',
  extra_disclaimer_code     varchar(24),
  content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft','confirmed')),
  confirmed_by text, confirmed_at timestamptz
)""")
    op.execute("""CREATE TABLE disclaimer_templates (
  code varchar(24) PRIMARY KEY, body text NOT NULL,
  applies_to varchar(16)[] NOT NULL DEFAULT '{}',
  content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft','confirmed')),
  confirmed_by text, confirmed_at timestamptz
)""")
    op.execute("""CREATE TABLE ui_labels (          
  code text PRIMARY KEY, group_name varchar(20) NOT NULL, text_ko text NOT NULL,
  content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft','confirmed'))
)""")
    op.execute("""CREATE TABLE fact_action_types (
  code        varchar(24) PRIMARY KEY,
  group_name  varchar(12) NOT NULL,
  name        text NOT NULL,
  label_ko    text NOT NULL,
  description text NOT NULL,
  verb_cues   text[] NOT NULL DEFAULT '{}',
  is_active   boolean NOT NULL DEFAULT true,
  merged_into varchar(24) REFERENCES fact_action_types(code),
  introduced_revision text
)""")
    op.execute("""CREATE TABLE emergency_cues (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  cue_text text NOT NULL, category varchar(16) NOT NULL, is_active boolean NOT NULL DEFAULT true,
  content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft','confirmed'))
)""")
    op.execute("""CREATE TABLE expert_resources (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  category varchar(16) NOT NULL,                 
  name text NOT NULL, contact_note text, url text,
  source_segment_id bigint REFERENCES legal_segments(id),
  official_source_url text, verified_at date, verified_by text,
  is_active boolean NOT NULL DEFAULT true,
  CHECK (source_segment_id IS NOT NULL OR (official_source_url IS NOT NULL AND verified_by IS NOT NULL))
)""")
    op.execute("""CREATE TABLE verifier_versions (
  version varchar(24) PRIMARY KEY, model_name text NOT NULL,
  prompt_hashes jsonb NOT NULL, params jsonb NOT NULL, calibration jsonb,
  status varchar(10) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','enabled','disabled'))
)""")
    op.execute("""CREATE TABLE verifier_controls (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind varchar(3) NOT NULL CHECK (kind IN ('pos','neg')),
  mutation varchar(16),
  claim_text text NOT NULL,
  segment_id bigint NOT NULL REFERENCES legal_segments(id),
  expected varchar(8) NOT NULL CHECK (expected IN ('support','reject'))
)""")


def downgrade():
    op.drop_table("verifier_controls")
    op.drop_table("verifier_versions")
    op.drop_table("expert_resources")
    op.drop_table("emergency_cues")
    op.drop_table("fact_action_types")
    op.drop_table("ui_labels")
    op.drop_table("disclaimer_templates")
    op.drop_table("domain_policies")
    op.drop_table("engine_parameters")
    op.drop_table("feature_flags")
    op.drop_table("coverage_profile")
    op.drop_table("source_policy")
    op.drop_table("law_aliases")
    op.drop_table("court_name_map")
    op.drop_table("domain_mappings")
    op.drop_table("legal_domains")
