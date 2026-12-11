"""Issue discovery M4: session."""

from alembic import op

revision = '20261129_issue_m4_session'
down_revision = '20261129_issue_m3_catalog'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE case_facts (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  analysis_id bigint NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,                      
  action_type varchar(24) NOT NULL REFERENCES fact_action_types(code),
  other_verb text,
  actor_role varchar(24), target_role varchar(24),
  object_text text, object_char_start int, object_char_end int,
  object_lexicon_ids bigint[] NOT NULL DEFAULT '{}',
  value_text text, value_num numeric, unit text, value_date date, date_raw text,
  date_status varchar(18) NOT NULL DEFAULT 'none'
    CHECK (date_status IN ('exact','relative_resolved','year_missing','none')),
  polarity varchar(12) NOT NULL CHECK (polarity IN ('affirmed','negated','hypothetical','asked')),
  attribution varchar(12) NOT NULL CHECK (attribution IN ('self','document','counterparty','third')),
  certainty varchar(8) NOT NULL CHECK (certainty IN ('stated','inferred')),
  conflict_group bigint,
  source_kind varchar(8) NOT NULL CHECK (source_kind IN ('document','turn')),
  source_id bigint NOT NULL, char_start int NOT NULL, char_end int NOT NULL,
  quote_sha256 varchar(64) NOT NULL,                
  extractor_version varchar(24) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (action_type <> 'other' OR other_verb IS NOT NULL)
)""")
    op.execute("""CREATE INDEX ix_case_facts_analysis ON case_facts(analysis_id, action_type)""")
    op.execute("""CREATE TABLE other_verb_stats (
  verb_norm text PRIMARY KEY, occurrences bigint NOT NULL DEFAULT 0,
  domain_counts jsonb NOT NULL DEFAULT '{}',
  first_seen timestamptz, last_seen timestamptz,
  status varchar(10) NOT NULL DEFAULT 'open' CHECK (status IN ('open','proposed','mapped','ignored')),
  proposed_type varchar(24)
)""")
    op.execute("""CREATE TABLE issue_matches (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  analysis_id bigint NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
  source varchar(12) NOT NULL CHECK (source IN ('catalog_t1','catalog_t2','retrieval','pattern','crosscheck')),
  issue_id bigint REFERENCES issue_catalog(id),
  basis_segment_ids bigint[] NOT NULL DEFAULT '{}',
  match_level varchar(10) NOT NULL CHECK (match_level IN ('full','partial','relevance')),
  grade char(1) CHECK (grade IN ('A','B')),
  suppressed_reason varchar(24),
  rank_key jsonb, match_report jsonb NOT NULL,       
  engine_version varchar(24) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE INDEX ix_issue_matches_analysis ON issue_matches(analysis_id, grade)""")
    op.execute("""CREATE TABLE card_feedback (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  match_id bigint NOT NULL REFERENCES issue_matches(id) ON DELETE CASCADE,
  kind varchar(12) NOT NULL CHECK (kind IN ('helpful','not_relevant','incorrect')),
  created_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE TABLE issue_card_snapshots (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  case_revision_id bigint NOT NULL REFERENCES case_revisions(id) ON DELETE CASCADE,                 
  analysis_id bigint NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
  schema_version varchar(8) NOT NULL, engine_version varchar(24) NOT NULL,
  catalog_revisions jsonb NOT NULL, coverage_as_of jsonb NOT NULL,
  cards jsonb NOT NULL,                             
  card_count smallint NOT NULL,
  contains_sensitive boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (case_revision_id)
)""")
    op.execute("""CREATE TABLE crosscheck_results (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  analysis_id bigint NOT NULL REFERENCES analyses(id) ON DELETE CASCADE,
  card_segment_ids bigint[] NOT NULL DEFAULT '{}',
  summary_segment_ids bigint[] NOT NULL DEFAULT '{}',
  only_card bigint[] NOT NULL DEFAULT '{}', only_summary bigint[] NOT NULL DEFAULT '{}',
  agreement numeric, engine_version varchar(24) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
)""")


def downgrade():
    op.drop_table("crosscheck_results")
    op.drop_table("issue_card_snapshots")
    op.drop_table("card_feedback")
    op.drop_table("issue_matches")
    op.drop_table("other_verb_stats")
    op.drop_table("case_facts")
