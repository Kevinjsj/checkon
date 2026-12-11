"""Apply the v1.2 source mapping, notes, and retention settings."""

from migrations.v12_seed_source import drop_stage, execute, merge, stage

revision = "20261128_v12_seed_data_v12"
down_revision = "20261128_v12_seed_data_v11"
branch_labels = None
depends_on = None

RESOLVER = """CREATE OR REPLACE VIEW public.v_question_schema_resolver AS
    SELECT s.document_type_id,s.purpose_code,s.required_sections,s.optional_sections,
           s.risk_patterns,s.prompt_template,s.result_template,s.question_reusable,s.question_mode_note
    FROM public.analysis_schemas s JOIN public.analysis_purposes p ON p.code=s.purpose_code
    WHERE s.question_reusable AND """


def upgrade():
    stage(patch=True)
    execute("""CREATE TABLE seed_v12_purpose_before AS SELECT p.code,p.domain_type_id AS before,t.code AS after
        FROM public.analysis_purposes p JOIN pg_temp.analysis_purposes s ON p.code=s.code
        LEFT JOIN pg_temp.document_types t ON s.domain_type_id=t.id
        WHERE p.domain_type_id IS DISTINCT FROM t.code""")
    execute("""UPDATE public.analysis_purposes p SET domain_type_id=b.after
        FROM public.seed_v12_purpose_before b WHERE p.code=b.code""")
    execute("""CREATE TABLE seed_v12_schema_before AS
        SELECT s.document_type_id,s.purpose_code,s.question_reusable AS before_reusable,
            s.question_mode_note AS before_note, source.question_reusable AS after_reusable,
            coalesce(nullif(s.question_mode_note,''),source.question_mode_note) AS after_note
        FROM public.analysis_schemas s JOIN pg_temp.analysis_purposes p ON p.code=s.purpose_code
        JOIN pg_temp.analysis_schemas source ON source.purpose_id=p.id
        LEFT JOIN pg_temp.document_types t ON t.id=source.document_type_id
        WHERE s.document_type_id=coalesce(t.code,'common')""")
    execute("""UPDATE public.analysis_schemas s SET question_reusable=b.after_reusable,question_mode_note=b.after_note
        FROM public.seed_v12_schema_before b
        WHERE (s.document_type_id,s.purpose_code)=(b.document_type_id,b.purpose_code)""")
    execute("ALTER TABLE public.analysis_schemas ALTER COLUMN question_reusable SET DEFAULT true")
    execute(RESOLVER + """(s.document_type_id=p.domain_type_id OR
        (p.code='common_info' AND p.domain_type_id IS NULL AND s.document_type_id='common'))""")
    merge("retention_policies", "target_table retain_days action",
          "SELECT target_table,retain_days,action FROM pg_temp.retention_policies")
    drop_stage()


def downgrade():
    execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM analysis_purposes p JOIN seed_v12_purpose_before b USING(code)
                   WHERE p.domain_type_id IS DISTINCT FROM b.after)
        OR EXISTS (SELECT 1 FROM analysis_schemas s JOIN seed_v12_schema_before b USING(document_type_id,purpose_code)
                   WHERE (s.question_reusable,s.question_mode_note) IS DISTINCT FROM (b.after_reusable,b.after_note))
        THEN RAISE EXCEPTION 'Seed patch data changed after migration'; END IF;
        END $$""")
    execute("""UPDATE analysis_schemas s SET question_reusable=b.before_reusable,question_mode_note=b.before_note
        FROM seed_v12_schema_before b WHERE (s.document_type_id,s.purpose_code)=(b.document_type_id,b.purpose_code)""")
    execute("""UPDATE analysis_purposes p SET domain_type_id=b.before
        FROM seed_v12_purpose_before b WHERE p.code=b.code""")
    execute("""DELETE FROM retention_policies r USING seed_v11_imported a
        WHERE a.table_name='retention_policies' AND to_jsonb(r) @> a.key AND to_jsonb(r)=a.original""")
    execute("DELETE FROM seed_v11_imported WHERE table_name='retention_policies'")
    execute("ALTER TABLE analysis_schemas ALTER COLUMN question_reusable SET DEFAULT false")
    execute(RESOLVER + "s.document_type_id=p.domain_type_id")
    execute("DROP TABLE seed_v12_schema_before, seed_v12_purpose_before")

