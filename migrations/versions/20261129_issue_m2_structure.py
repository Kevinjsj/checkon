"""Issue discovery M2: structure."""

from alembic import op

revision = '20261129_issue_m2_structure'
down_revision = '20261129_issue_m1_policy'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE law_article_index (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  law_document_id bigint NOT NULL REFERENCES legal_documents(id),
  version_id      bigint NOT NULL REFERENCES legal_versions(id),
  segment_id      bigint NOT NULL REFERENCES legal_segments(id),
  unit_kind       varchar(12) NOT NULL CHECK (unit_kind IN ('article','paragraph','heading','addendum','other')),
  article_no int, article_branch int, paragraph_no int, article_title text,
  index_status    varchar(10) NOT NULL DEFAULT 'ok' CHECK (index_status IN ('ok','mismatch')),
  parser_version  varchar(20) NOT NULL,
  ingest_run_id   uuid,
  UNIQUE (segment_id, parser_version)
)""")
    op.execute("""CREATE INDEX ix_lai_key ON law_article_index(law_document_id, article_no, article_branch, paragraph_no)
  WHERE index_status='ok'""")
    op.execute("""CREATE TABLE prec_facets (
  prec_document_id bigint PRIMARY KEY REFERENCES legal_documents(id),
  decision_date date,
  date_status varchar(14) NOT NULL CHECK (date_status IN ('ok','missing','era_converted','unparseable')),
  court_name_norm text, court_tier varchar(14),
  case_domain varchar(10) CHECK (case_domain IN ('civil','criminal','tax','admin','family','patent','other')),
  normalizer_version varchar(20) NOT NULL, ingest_run_id uuid,
  updated_at timestamptz NOT NULL DEFAULT now()
)""")
    op.execute("""CREATE INDEX ix_prec_facets_filter ON prec_facets(case_domain, court_tier, decision_date DESC)""")
    op.execute("""CREATE TABLE prec_statute_refs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  prec_document_id  bigint NOT NULL REFERENCES legal_documents(id),
  source_segment_id bigint NOT NULL REFERENCES legal_segments(id),
  item_ordinal int NOT NULL, ref_ordinal int NOT NULL,
  raw_item_text text NOT NULL, law_name_text text,
  article_no int, article_branch int, paragraph_no int, subitem_text varchar(30),
  old_law_marked boolean NOT NULL DEFAULT false, old_law_note text,
  parse_status varchar(10) NOT NULL CHECK (parse_status IN ('parsed','partial','failed')),
  law_document_id bigint REFERENCES legal_documents(id),
  law_version_id  bigint REFERENCES legal_versions(id),
  law_segment_id  bigint REFERENCES legal_segments(id),
  link_status varchar(20) NOT NULL
    CHECK (link_status IN ('resolved','law_not_in_db','law_ambiguous','article_unresolved','parse_failed')),
  resolution_method varchar(12) CHECK (resolution_method IN ('exact_title','alias','manual')),
  parser_version varchar(20) NOT NULL, ingest_run_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_segment_id, item_ordinal, ref_ordinal, parser_version),
  CHECK ((link_status='resolved') = (law_segment_id IS NOT NULL))
)""")
    op.execute("""CREATE INDEX ix_psr_law_segment   ON prec_statute_refs(law_segment_id) WHERE link_status='resolved'""")
    op.execute("""CREATE INDEX ix_psr_law_document  ON prec_statute_refs(law_document_id, link_status)""")
    op.execute("""CREATE INDEX ix_psr_prec_document ON prec_statute_refs(prec_document_id)""")
    op.execute("""CREATE INDEX ix_psr_run           ON prec_statute_refs(ingest_run_id)""")
    op.execute("""CREATE TABLE chunk_scope (
  chunk_id bigint PRIMARY KEY REFERENCES search_chunks(id),
  document_id bigint NOT NULL REFERENCES legal_documents(id),
  segment_id  bigint NOT NULL REFERENCES legal_segments(id),
  source_type varchar(10) NOT NULL,
  collection_method varchar(6),
  segment_kind varchar(18) NOT NULL CHECK (segment_kind IN
    ('article','paragraph','heading','addendum','holding','summary','ref_statutes','ref_precedents',
     'reason','order','parties','claims','body','easylaw_section','other')),
  domain_codes varchar(16)[] NOT NULL DEFAULT '{}',
  court_tier varchar(14), decision_year smallint,
  search_tier smallint NOT NULL,        
  is_active boolean NOT NULL DEFAULT true,
  ingest_run_id uuid
)""")
    op.execute("""CREATE INDEX ix_cs_domain ON chunk_scope USING gin (domain_codes)""")
    op.execute("""CREATE INDEX ix_cs_scope  ON chunk_scope (source_type, segment_kind, search_tier) WHERE is_active""")
    op.execute("""CREATE TABLE object_lexicon (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  term text NOT NULL, term_norm text NOT NULL,
  domain_codes varchar(16)[] NOT NULL DEFAULT '{}',
  source varchar(16) NOT NULL CHECK (source IN ('law_title','easylaw_heading','law_definition','manual')),
  source_segment_id bigint REFERENCES legal_segments(id),
  is_active boolean NOT NULL DEFAULT true,
  UNIQUE (term_norm, source_segment_id)
)""")
    op.execute("""CREATE INDEX ix_ol_norm ON object_lexicon(term_norm)""")
    op.execute("""CREATE TABLE object_synonyms (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  lexicon_id bigint NOT NULL REFERENCES object_lexicon(id),
  synonym text NOT NULL, synonym_norm text NOT NULL,
  source varchar(16) NOT NULL CHECK (source IN ('law_text','spacing_variant','manual'))
)""")
    op.execute("""CREATE INDEX ix_os_norm ON object_synonyms(synonym_norm)""")
    op.execute("""CREATE MATERIALIZED VIEW mv_statute_precedent_stats AS
SELECT r.law_segment_id, r.law_document_id, f.case_domain, f.court_tier,
       count(DISTINCT r.prec_document_id) AS prec_count,
       max(f.decision_date) AS latest_decision
FROM prec_statute_refs r JOIN prec_facets f ON f.prec_document_id = r.prec_document_id
WHERE r.link_status = 'resolved'
GROUP BY 1,2,3,4
WITH NO DATA""")
    op.execute("""CREATE UNIQUE INDEX ux_mv_stats ON mv_statute_precedent_stats
  (law_segment_id, COALESCE(case_domain,''), COALESCE(court_tier,''))""")


def downgrade():
    op.execute("DROP MATERIALIZED VIEW mv_statute_precedent_stats")
    op.drop_table("object_synonyms")
    op.drop_table("object_lexicon")
    op.drop_table("chunk_scope")
    op.drop_table("prec_statute_refs")
    op.drop_table("prec_facets")
    op.drop_table("law_article_index")
