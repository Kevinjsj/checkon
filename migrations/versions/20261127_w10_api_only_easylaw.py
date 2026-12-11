"""W10 D51: retain PDF data but exclude it from service evidence."""
from alembic import op

revision = "20261127_w10_api_only_easylaw"
down_revision = "20261129_issue_ui_labels"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""UPDATE source_policy SET enabled_for_service=false,updated_at=now()
        WHERE source_type='easylaw' AND collection_method='pdf'""")
    op.execute("""UPDATE chunk_scope SET search_tier=3
        WHERE source_type='easylaw' AND collection_method='pdf' AND search_tier<>3""")
    op.execute("""UPDATE issue_catalog SET status='draft'
        WHERE pdf_dependent=true AND status NOT IN ('draft','retired')""")
    op.execute("""UPDATE catalog_candidates SET status='draft',
        validation=coalesce(validation,'{}'::jsonb) || '{"state":"pdf_source_disabled"}'::jsonb
        WHERE origin='easylaw' AND draft->>'collection_method'='pdf' AND status<>'draft'""")
    op.execute("""UPDATE coverage_profile SET
        display_text='생활법령은 API 경로의 자료만 제공합니다. 수집되지 않은 분야는 근거에 포함되지 않습니다.',
        known_gaps=array_append(array_remove(known_gaps,'PDF 사용'), 'API 미수집 분야'),
        content_status='draft',confirmed_by=NULL,confirmed_at=NULL
        WHERE source_type='easylaw'""")


def downgrade():
    raise RuntimeError("D51 API-only source policy is a user decision; use a new reviewed revision to change it.")
