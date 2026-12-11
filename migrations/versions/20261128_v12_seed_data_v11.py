"""Import the audited v1.1 source into the existing code-keyed tables."""

from migrations.v12_seed_source import ROLE_CODES, KEYS, drop_stage, execute, merge, stage

revision = "20261128_v12_seed_data_v11"
down_revision = "20261127_v12_retention"
branch_labels = None
depends_on = None


def upgrade():
    execute("""CREATE TABLE seed_v11_imported (
        table_name text NOT NULL, key jsonb NOT NULL, original jsonb NOT NULL,
        PRIMARY KEY(table_name,key))""")
    stage()
    default = ROLE_CODES.format(role="d.default_role")
    opposite = ROLE_CODES.format(role="d.opposite_role")
    # Parent before children. Common (NULL in the source) uses the runtime common key.
    merge("document_types", "code name default_role opposite_role",
          "SELECT code,name,'both','{}'::jsonb FROM pg_temp.document_types WHERE parent_id IS NULL")
    merge("document_types", "code name parent_code default_role opposite_role",
          f"""SELECT d.code,d.name,parent.code,{default},jsonb_build_object({default},{opposite},{opposite},{default})
              FROM pg_temp.document_types d JOIN pg_temp.document_types parent ON d.parent_id=parent.id""")
    merge("document_type_signals", "document_type_id signal_type signal_value weight",
          """SELECT t.code,s.signal_type,s.signal_value,s.weight FROM pg_temp.document_type_signals s
              JOIN pg_temp.document_types t ON s.document_type_id=t.id""")
    merge("analysis_purposes", "code label keywords fill_priority",
          """SELECT code,name,keywords,CASE fill_priority WHEN 'critical' THEN 2
              WHEN 'quality' THEN 1 ELSE 0 END FROM pg_temp.analysis_purposes""")
    merge("clarify_policies", "field_name fill_priority priority_order fallback_value",
          """SELECT CASE field_name WHEN 'document_hint' THEN 'document_type_id' ELSE field_name END,
              fill_priority,priority_order,fallback_value FROM pg_temp.clarify_policies""")
    merge("analysis_schemas", "document_type_id purpose_code required_sections optional_sections risk_patterns prompt_template result_template",
          """SELECT coalesce(t.code,'common'),p.code,to_jsonb(s.required_sections),to_jsonb(s.optional_sections),
              s.risk_patterns,s.prompt_template,to_jsonb(s.result_template) FROM pg_temp.analysis_schemas s
              JOIN pg_temp.analysis_purposes p ON p.id=s.purpose_id
              LEFT JOIN pg_temp.document_types t ON t.id=s.document_type_id""")
    role = ROLE_CODES.format(role="o.role")
    merge("role_overlays", "document_type_id purpose_code role extra_risk_patterns extra_prompt",
          f"""SELECT t.code,p.code,{role},o.extra_risk_patterns,o.extra_prompt FROM pg_temp.role_overlays o
              JOIN pg_temp.analysis_purposes p ON p.id=o.purpose_id
              JOIN pg_temp.document_types t ON t.id=o.document_type_id""")
    drop_stage()


def downgrade():
    # Row comparisons make later edits and foreign-key dependencies explicit.
    for table in reversed(tuple(KEYS)[:-1]):
        execute(f"""DO $$ BEGIN IF EXISTS (
            SELECT 1 FROM public.{table} row JOIN seed_v11_imported audit
            ON audit.table_name='{table}' AND to_jsonb(row) @> audit.key
            WHERE (to_jsonb(row) - 'updated_at') <> (audit.original - 'updated_at')
        ) THEN RAISE EXCEPTION 'Seed row changed since import: {table}'; END IF; END $$""")
        execute(f"""DELETE FROM public.{table} row USING seed_v11_imported audit
            WHERE audit.table_name='{table}' AND to_jsonb(row) @> audit.key""")
    execute("DROP TABLE seed_v11_imported")

