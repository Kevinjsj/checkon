"""Update service_promise ui_labels to reflect current CHECKON contract review capabilities."""
from __future__ import annotations

from alembic import op

revision = "20261204_service_notice"
down_revision = "20261201_w13_6step"
branch_labels = None
depends_on = None

NEW_SHORT = (
    "첨부·입력한 계약서·약관의 핵심 조건과 불공정·누락 위험을 법령·판례 근거와 함께 검토하고, "
    "수정 초안 PDF 생성을 지원하는 사전 점검 서비스입니다. 법률 자문·결과 보증을 제공하지 않습니다."
)
NEW_DETAIL = (
    "PDF·DOCX·HWPX·TXT 및 여러 장의 계약서 이미지를 자동 정렬·판독하여 8개 주요 계약·약관 유형별 요약표, "
    "수정·보완 가이드, 변경 대비표 포함 인쇄용 수정 계약서 PDF 초안을 제공합니다. "
    "생성된 분석 결과와 수정 예시 문구는 서명 전 참고용이며, 최종 계약 체결 및 법적 분쟁 대응은 법률 전문가의 확인이 필요합니다."
)

OLD_SHORT = "사실관계를 바탕으로 관련 규정을 찾는 법률 정보 안내 서비스입니다. 법률 자문·결과 예측을 제공하지 않습니다."
OLD_DETAIL = "입력한 질문과 문서는 관련 법령·판례·생활법령 API 근거를 확인하는 참고 용도로만 쓰이며, 구체적인 사건 판단과 기한 계산은 전문가 확인이 필요합니다."


def upgrade() -> None:
    for code, txt in (("service_promise_short", NEW_SHORT), ("service_promise_detail", NEW_DETAIL)):
        safe_txt = txt.replace("'", "''")
        op.execute(f"""
            INSERT INTO ui_labels (code, group_name, text_ko, content_status)
            VALUES ('{code}', 'w11_ui', '{safe_txt}', 'draft')
            ON CONFLICT (code) DO UPDATE SET text_ko = EXCLUDED.text_ko
        """)


def downgrade() -> None:
    for code, txt in (("service_promise_short", OLD_SHORT), ("service_promise_detail", OLD_DETAIL)):
        safe_txt = txt.replace("'", "''")
        op.execute(f"""
            INSERT INTO ui_labels (code, group_name, text_ko, content_status)
            VALUES ('{code}', 'w11_ui', '{safe_txt}', 'draft')
            ON CONFLICT (code) DO UPDATE SET text_ko = EXCLUDED.text_ko
        """)
