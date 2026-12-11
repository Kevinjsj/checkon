"""Load audited source SQL into temporary tables using its original column types."""

from hashlib import sha256
from pathlib import Path
import re

from alembic import op
from sqlalchemy import DDL

SEEDS = Path(__file__).resolve().parents[1] / "db" / "seeds"
HASHES = {
    "seed_v1.1.sql": "d676cc558e610e0c194fdaadf76120aaca8f236969ef77f9df271821843e6bb5",
    "seed_v1.2_patch.sql": "3f6a0e2da5247b52b4204288ada6073b1a8aed9305afacd3fd6680d76c67e976",
}
TABLES = (
    "document_types", "document_type_signals", "analysis_purposes", "clarify_policies",
    "analysis_schemas", "role_overlays", "retention_policies",
)
KEYS = {
    "document_types": ("code",), "document_type_signals": ("document_type_id", "signal_type", "signal_value"),
    "analysis_purposes": ("code",), "clarify_policies": ("field_name",),
    "analysis_schemas": ("document_type_id", "purpose_code"),
    "role_overlays": ("document_type_id", "purpose_code", "role"), "retention_policies": ("target_table",),
}
ROLE_CODES = """CASE {role} WHEN '임차인' THEN 'tenant' WHEN '임대인' THEN 'landlord'
    WHEN '근로자' THEN 'employee' WHEN '사용자' THEN 'employer'
    WHEN '채무자' THEN 'borrower' WHEN '채권자' THEN 'lender' ELSE {role} END"""


def source(name):
    raw = (SEEDS / name).read_bytes()
    if sha256(raw).hexdigest() != HASHES[name]:
        raise RuntimeError(f"Seed source hash mismatch: {name}")
    return raw.decode("utf-8-sig")


def execute(sql):
    op.execute(DDL(sql.replace("%", "%%")))


def stage(patch=False):
    definitions = (
        "document_types(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, parent_id bigint, code text UNIQUE, "
        "name text, description text, is_active boolean DEFAULT true, default_role text, opposite_role text)",
        "document_type_signals(document_type_id bigint, signal_type text, signal_value text, weight real)",
        "analysis_purposes(id bigint GENERATED ALWAYS AS IDENTITY, code text UNIQUE, name text, "
        "keywords text[], fill_priority text, is_active boolean DEFAULT true)",
        "clarify_policies(field_name text PRIMARY KEY, fill_priority text, priority_order integer, "
        "question_template text, fallback_value text)",
        "analysis_schemas(id bigint GENERATED ALWAYS AS IDENTITY, document_type_id bigint, purpose_id bigint, "
        "required_sections text[], optional_sections text[], risk_patterns jsonb, prompt_template text, "
        "result_template text, is_active boolean DEFAULT true, UNIQUE NULLS NOT DISTINCT(document_type_id,purpose_id))",
        "role_overlays(document_type_id bigint, purpose_id bigint, role text, extra_risk_patterns jsonb, "
        "extra_prompt text, UNIQUE(document_type_id,purpose_id,role))",
        "retention_policies(target_table text PRIMARY KEY, retain_days integer, action text)",
    )
    for definition in definitions:
        execute(f"CREATE TEMP TABLE {definition} ON COMMIT DROP")
    raw = source("seed_v1.1.sql")
    # Alembic supplies the transaction. The source INSERT statements remain intact.
    for statement in re.split(r"(?m)^(?=INSERT INTO )", raw.replace("BEGIN;", "").replace("COMMIT;", ""))[1:]:
        execute(statement)
    execute("""DO $$ BEGIN
        IF (SELECT count(*) FROM document_types) <> 4 OR (SELECT count(*) FROM document_type_signals) <> 45
            OR (SELECT count(*) FROM analysis_purposes) <> 11 OR (SELECT count(*) FROM analysis_schemas) <> 13
            OR (SELECT count(*) FROM role_overlays) <> 4 OR (SELECT count(*) FROM clarify_policies) <> 3
        THEN RAISE EXCEPTION 'Unexpected source seed row counts'; END IF;
        END $$""")
    if patch:
        raw = source("seed_v1.2_patch.sql")
        mapping = raw[raw.index("ALTER TABLE analysis_purposes"):raw.index("-- 질문 흐름 스키마")]
        for statement in re.split(r";\s*(?=ALTER TABLE|UPDATE|--)", mapping.strip()):
            execute(statement)
        retention = re.search(r"(?ms)^INSERT INTO retention_policies\b.*?^ON CONFLICT .*?;", raw)
        if retention is None:
            raise RuntimeError("Missing source retention statement")
        execute(retention[0])


def drop_stage():
    for table in reversed(TABLES):
        execute(f"DROP TABLE pg_temp.{table}")


def merge(table, columns, query):
    names = ", ".join(columns.split())
    parts = ", ".join(f"'{key}', {key}" for key in KEYS[table])
    execute(f"""WITH inserted AS (
        INSERT INTO public.{table} ({names}) {query} ON CONFLICT DO NOTHING RETURNING *
    ) INSERT INTO public.seed_v11_imported (table_name, key, original)
        SELECT '{table}', jsonb_build_object({parts}), to_jsonb(inserted) FROM inserted""")

