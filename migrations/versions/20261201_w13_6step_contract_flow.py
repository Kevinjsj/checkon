"""W13: Add terms.insurance document type, signals, schema, and role overlays for 6-step contract review."""
from __future__ import annotations

import json
from alembic import op

revision = "20261201_w13_6step"
down_revision = "20261130_w12_contract"
branch_labels = None
depends_on = None


def _j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("'", "''")


def upgrade() -> None:
    op.execute("""
        INSERT INTO document_types (code, name, parent_code, default_role, opposite_role, confidence_threshold)
        VALUES
            ('terms.insurance', '보험·금융 약관', 'contract', 'consumer',
             '{"provider": "consumer", "consumer": "provider"}'::jsonb, 0.40)
        ON CONFLICT (code) DO UPDATE
        SET name = EXCLUDED.name,
            parent_code = EXCLUDED.parent_code,
            default_role = EXCLUDED.default_role,
            opposite_role = EXCLUDED.opposite_role,
            confidence_threshold = EXCLUDED.confidence_threshold
    """)

    signals = [
        ("terms.insurance", "title", "보통약관", 2.4),
        ("terms.insurance", "title", "특별약관", 2.2),
        ("terms.insurance", "title", "보험약관", 2.4),
        ("terms.insurance", "party", "계약자", 1.2),
        ("terms.insurance", "party", "피보험자", 1.4),
        ("terms.insurance", "party", "보험회사", 1.4),
        ("terms.insurance", "keyword", "보험료", 1.3),
        ("terms.insurance", "keyword", "보험금", 1.3),
        ("terms.insurance", "keyword", "알릴 의무", 1.4),
        ("terms.insurance", "keyword", "면책", 0.9),
        ("terms.insurance", "section", "보상하지 아니하는 손해", 1.6),
    ]
    values_sql = ",\n".join(
        f"('{dt}', '{st}', '{sv}', {w})" for dt, st, sv, w in signals
    )
    op.execute(f"""
        INSERT INTO document_type_signals (document_type_id, signal_type, signal_value, weight)
        VALUES {values_sql}
        ON CONFLICT (document_type_id, signal_type, signal_value) DO UPDATE
        SET weight = EXCLUDED.weight
    """)

    op.execute("""
        INSERT INTO analysis_purposes (code, label, keywords, fill_priority, domain_type_id)
        VALUES
            ('insurance_terms_review', '보험·금융약관 보장·면책·의무 검토',
             ARRAY['보험약관','보통약관','보험금','면책','알릴 의무','청약철회'], 9, 'terms.insurance')
        ON CONFLICT (code) DO UPDATE
        SET label = EXCLUDED.label,
            keywords = EXCLUDED.keywords,
            domain_type_id = EXCLUDED.domain_type_id
    """)

    patterns = [
        {"desc": "약관 설명·교부 의무 위반 또는 부당한 설명 간주 조항 (상법·약관규제법 제3조)", "level": "critical",
         "pattern": r"(설명의무|약관\s*교부).{0,25}(면제|책임.{0,10}없|동의한\s*것으로\s*간주)"},
        {"desc": "광범위한 보상 면책 또는 중과실과 무관한 포괄 면책 조항", "level": "warn",
         "pattern": r"(보상하지\s*아니하는\s*손해|지급하지\s*않).{0,30}(일체|어떠한\s*경우|포괄)"},
        {"desc": "청약철회·계약해지 또는 해지환급금 부당 제한 조항", "level": "critical",
         "pattern": r"(청약\s*철회|해지환급금).{0,25}(불가|반환하지\s*않|소멸)"},
        {"desc": "계약 전·후 알릴 의무(고지의무) 위반 시 과도한 해지·부지급 효과", "level": "warn",
         "pattern": r"(알릴\s*의무|통지의무).{0,25}(즉시\s*해지|일체\s*지급하지\s*않)"},
    ]
    op.execute(f"""
        INSERT INTO analysis_schemas
            (document_type_id, purpose_code, risk_patterns, prompt_template, question_reusable, question_mode_note)
        VALUES (
            'terms.insurance',
            'insurance_terms_review',
            '{_j(patterns)}'::jsonb,
            '상법(보험편), 약관의 규제에 관한 법률, 금융소비자보호법 기준으로 설명의무·면책사유·청약철회·알릴 의무를 검토합니다.',
            true,
            '보험·금융 약관은 보장 범위, 면책사유, 계약 전후 알릴 의무, 청약철회 기한을 중심으로 확인하세요.'
        )
        ON CONFLICT (document_type_id, purpose_code) DO UPDATE
        SET risk_patterns = EXCLUDED.risk_patterns,
            prompt_template = EXCLUDED.prompt_template,
            question_reusable = EXCLUDED.question_reusable,
            question_mode_note = EXCLUDED.question_mode_note
    """)

    overlays = [
        ("terms.insurance", "insurance_terms_review", "consumer",
         [{"desc": "가입자(계약자)에게 불리한 면책·부지급 확대 조항", "level": "warn",
           "pattern": r"(보상하지\s*않|지급\s*제한|실효)"}],
         "가입자(계약자) 입장에서는 보장 개시 시점, 면책사유, 계약 전후 알릴 의무 및 청약철회·해지환급금 기한을 꼭 확인하세요."),
        ("terms.insurance", "insurance_terms_review", "provider",
         [{"desc": "약관 명시·설명의무 미이행 시 면책조항 효력 상실 위험(약관규제법 제3조)", "level": "critical",
           "pattern": r"(면책|보상하지\s*않)"}],
         "보험·금융사업자 입장에서는 중요 내용 설명·교부 의무 준수 여부와 고지의무 해지 제척기간 법정 요건 일치 여부를 점검하세요."),
    ]
    for dt, pc, role, pats, prompt in overlays:
        op.execute(f"""
            INSERT INTO role_overlays (document_type_id, purpose_code, role, extra_risk_patterns, extra_prompt)
            VALUES ('{dt}', '{pc}', '{role}', '{_j(pats)}'::jsonb, '{prompt}')
            ON CONFLICT (document_type_id, purpose_code, role) DO UPDATE
            SET extra_risk_patterns = EXCLUDED.extra_risk_patterns,
                extra_prompt = EXCLUDED.extra_prompt
        """)


def downgrade() -> None:
    op.execute("DELETE FROM role_overlays WHERE document_type_id='terms.insurance'")
    op.execute("DELETE FROM analysis_schemas WHERE document_type_id='terms.insurance'")
    op.execute("DELETE FROM analysis_purposes WHERE code='insurance_terms_review'")
    op.execute("DELETE FROM document_types WHERE code='terms.insurance'")
