"""Expand analysis_schemas, role_overlays, domain_mappings for 5 new families and add Playbook revisions & feedback tables.

Revision ID: 20261204_playbook_v2_expansion
Revises: 20261204_playbook_schema
Create Date: 2026-12-04 17:00:00.000000
"""
from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from checkon.ai.playbook_seed import seed_playbooks

revision: str = "20261204_playbook_v2_expansion"
down_revision: Union[str, Sequence[str], None] = "20261204_playbook_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NEW_PURPOSES = (
    ("franchise_review", "가맹·대리점 영업지역·필수품목·해지 검토", ["가맹", "대리점", "영업지역", "로열티", "정보공개서"], 10, "contract.franchise_agency"),
    ("ip_creative_review", "저작권·창작물 권리귀속·정산 검토", ["저작권", "웹툰", "콘텐츠", "2차적저작물", "인세"], 10, "contract.ip_creative"),
    ("invest_review", "투자·동업 지분·회계·책임 검토", ["투자", "동업", "지분", "이해관계인", "주주간"], 10, "contract.invest_partner"),
    ("settlement_review", "화해·합의금·부제소·면책 검토", ["화해", "합의", "합의금", "부제소", "고소취하"], 10, "contract.settlement"),
    ("consumer_terms_review", "생활·여가·상조 약관 환불·위약금 검토", ["회원권", "헬스", "상조", "여행", "중도해지"], 10, "terms.consumer_life"),
)

_NEW_SCHEMAS = (
    (
        "contract.franchise_agency",
        "franchise_review",
        ["당사자", "영업표지", "가맹금", "영업지역", "계약기간"],
        ["특약사항"],
        [
            {"level": "critical", "desc": "영업지역·필수품목 일방 제한", "pattern": r"(?:영업지역|필수품목).{0,25}(?:침해|일방|자유로이)"},
            {"level": "critical", "desc": "정보공개서 숙고기간 배제", "pattern": r"정보공개서.{0,25}(?:생략|포기|소급)"},
        ],
    ),
    (
        "contract.ip_creative",
        "ip_creative_review",
        ["당사자", "대상 저작물", "권리 범위", "대가·정산"],
        ["2차적저작물", "특약사항"],
        [
            {"level": "critical", "desc": "무상 2차적저작물 일괄 양도", "pattern": r"2차적?\s*저작물.{0,30}(?:무상|대가\s*없이|포괄).{0,18}(?:양도|귀속)"},
            {"level": "critical", "desc": "저작인격권 포기 강제", "pattern": r"(?:저작인격권|성명표시권).{0,25}(?:포기|행사하지\s*않)"},
        ],
    ),
    (
        "contract.invest_partner",
        "invest_review",
        ["투자자·회사", "투자금·지분", "회계·동의권"],
        ["이해관계인 책임", "특약사항"],
        [
            {"level": "critical", "desc": "회계 비공개·이익분배 몰수", "pattern": r"(?:회계장부|결산).{0,20}(?:공개하지\s*않|단독\s*확정|몰수)"},
            {"level": "critical", "desc": "이해관계인 포괄 연대책임", "pattern": r"(?:이해관계인|대표자).{0,25}(?:연대하여\s*책임|개인\s*재산으로)"},
        ],
    ),
    (
        "contract.settlement",
        "settlement_review",
        ["당사자", "분쟁·합의 대상", "합의금·지급일", "종결 효력"],
        ["비밀유지"],
        [
            {"level": "critical", "desc": "공익·기관 신고 금지 특약", "pattern": r"(?:수사기관|감독기관|공익).{0,20}(?:신고|고발).{0,15}금지"},
            {"level": "warn", "desc": "미완납 시 즉시 부제소 포기", "pattern": r"(?:지급\s*여부와\s*무관|즉시).{0,20}(?:부제소|고소\s*취하)"},
        ],
    ),
    (
        "terms.consumer_life",
        "consumer_terms_review",
        ["사업자·회원", "이용권·기간", "중도해지·환불"],
        ["위약금 상한"],
        [
            {"level": "critical", "desc": "할인회원 환불 불가·과다 위약금", "pattern": r"(?:중도\s*해지|환불).{0,18}(?:불가|안\s*됨|30%|40%|50%)"},
        ],
    ),
)

_NEW_OVERLAYS = (
    ("contract.franchise_agency", "franchise_review", "contractor", [{"level": "critical", "desc": "가맹점주 해지 유예 배제", "pattern": r"즉시.{0,12}(?:가맹)?계약.{0,8}해지"}]),
    ("contract.franchise_agency", "franchise_review", "client", [{"level": "warn", "desc": "영업비밀·브랜드 관리 조항 확인", "pattern": r"영업비밀|상표"}]),
    ("contract.ip_creative", "ip_creative_review", "contractor", [{"level": "critical", "desc": "수익정산 공개 거부", "pattern": r"정산.{0,20}(?:공개하지\s*않|유보)"}]),
    ("contract.ip_creative", "ip_creative_review", "client", [{"level": "warn", "desc": "저작물 인도 기한·범위 확인", "pattern": r"납품|인도"}]),
    ("contract.invest_partner", "invest_review", "recipient", [{"level": "critical", "desc": "창업자 연대책임 위험", "pattern": r"이해관계인.{0,25}연대"}]),
    ("contract.invest_partner", "invest_review", "discloser", [{"level": "warn", "desc": "동의권·회계보고 주기 확인", "pattern": r"동의권|회계"}]),
    ("contract.settlement", "settlement_review", "buyer", [{"level": "warn", "desc": "합의금 완납 조건 및 면책 범위 확인", "pattern": r"완납|부제소"}]),
    ("contract.settlement", "settlement_review", "seller", [{"level": "warn", "desc": "동일 사안 추가 청구 차단 확인", "pattern": r"종결|면책"}]),
    ("terms.consumer_life", "consumer_terms_review", "consumer", [{"level": "critical", "desc": "소비자분쟁해결기준 초과 위약금", "pattern": r"위약금.{0,15}(?:20|30|40|50)%"}]),
    ("terms.consumer_life", "consumer_terms_review", "provider", [{"level": "warn", "desc": "시설·이용수칙 위약 기준 명시", "pattern": r"이용\s*수칙|환불"}]),
)


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Revision history & Playbook feedback tables
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS playbook_template_revisions (
            id BIGSERIAL PRIMARY KEY,
            template_id BIGINT NOT NULL REFERENCES standard_templates(id) ON DELETE CASCADE,
            version_tag VARCHAR(64) NOT NULL,
            change_summary TEXT NOT NULL,
            changed_by VARCHAR(64) NOT NULL DEFAULT 'system',
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_playbook_template_revisions_tid ON playbook_template_revisions (template_id);

        CREATE TABLE IF NOT EXISTS playbook_feedback (
            id BIGSERIAL PRIMARY KEY,
            session_id UUID NULL,
            document_type_id TEXT NULL REFERENCES document_types(code) ON DELETE SET NULL,
            playbook_rule_id BIGINT NULL REFERENCES playbook_rules(id) ON DELETE SET NULL,
            clause_index INTEGER NULL,
            clause_title VARCHAR(160) NULL,
            feedback_kind VARCHAR(24) NOT NULL,
            user_note TEXT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'open',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_playbook_feedback_rule ON playbook_feedback (playbook_rule_id);
        CREATE INDEX IF NOT EXISTS ix_playbook_feedback_status ON playbook_feedback (status);
        """
    )

    # 2. Dedicated purposes, analysis_schemas, role_overlays for 5 new families
    for code, label, kws, prio, dt_id in _NEW_PURPOSES:
        bind.execute(
            sa.text(
                """
                INSERT INTO analysis_purposes (code, label, keywords, fill_priority, domain_type_id, updated_at)
                VALUES (:c, :lbl, :kws, :prio, :dt, now())
                ON CONFLICT (code) DO UPDATE SET
                    label = EXCLUDED.label,
                    keywords = EXCLUDED.keywords,
                    fill_priority = EXCLUDED.fill_priority,
                    domain_type_id = EXCLUDED.domain_type_id,
                    updated_at = now()
                """
            ),
            {"c": code, "lbl": label, "kws": kws, "prio": prio, "dt": dt_id},
        )

    for dt_id, pcode, req_s, opt_s, pats in _NEW_SCHEMAS:
        bind.execute(
            sa.text(
                """
                INSERT INTO analysis_schemas (
                    document_type_id, purpose_code, required_sections, optional_sections,
                    risk_patterns, prompt_template, result_template, question_reusable,
                    question_mode_note, updated_at
                )
                VALUES (
                    :dt, :pc, CAST(:req AS jsonb), CAST(:opt AS jsonb),
                    CAST(:pats AS jsonb), '', '{}'::jsonb, true, '', now()
                )
                ON CONFLICT (document_type_id, purpose_code) DO UPDATE SET
                    required_sections = EXCLUDED.required_sections,
                    optional_sections = EXCLUDED.optional_sections,
                    risk_patterns = EXCLUDED.risk_patterns,
                    updated_at = now()
                """
            ),
            {
                "dt": dt_id,
                "pc": pcode,
                "req": json.dumps(req_s, ensure_ascii=False),
                "opt": json.dumps(opt_s, ensure_ascii=False),
                "pats": json.dumps(pats, ensure_ascii=False),
            },
        )

    for dt_id, pcode, role, pats in _NEW_OVERLAYS:
        bind.execute(
            sa.text(
                """
                INSERT INTO role_overlays (
                    document_type_id, purpose_code, role, extra_risk_patterns, extra_prompt, updated_at
                )
                VALUES (:dt, :pc, :role, CAST(:pats AS jsonb), '', now())
                ON CONFLICT (document_type_id, purpose_code, role) DO UPDATE SET
                    extra_risk_patterns = EXCLUDED.extra_risk_patterns,
                    updated_at = now()
                """
            ),
            {
                "dt": dt_id,
                "pc": pcode,
                "role": role,
                "pats": json.dumps(pats, ensure_ascii=False),
            },
        )

    # 3. Domain mappings for new contract/terms keywords
    for kw, dom in (
        ("가맹계약", "consumer"),
        ("대리점거래", "consumer"),
        ("저작권", "civil"),
        ("2차적저작물", "civil"),
        ("벤처투자", "finance"),
        ("동업", "finance"),
        ("화해", "civil"),
        ("합의금", "civil"),
        ("상조", "consumer"),
        ("회원권", "consumer"),
    ):
        bind.execute(
            sa.text(
                """
                INSERT INTO domain_mappings (map_kind, key_text, domain_code, priority)
                SELECT 'manual', CAST(:kw AS text), CAST(:dom AS text), 10
                WHERE NOT EXISTS (
                    SELECT 1 FROM domain_mappings WHERE map_kind='manual' AND key_text=CAST(:kw AS text) AND domain_code=CAST(:dom AS text)
                )
                """
            ),
            {"kw": kw, "dom": dom},
        )

    # 4. Seed expanded Playbook rules, slots, legal refs, and baseline template revisions
    session = Session(bind=bind)
    seed_playbooks(session)
    bind.execute(
        sa.text(
            """
            INSERT INTO playbook_template_revisions (template_id, version_tag, change_summary, changed_by, is_active)
            SELECT st.id, COALESCE(st.standard_version, '2025-rev'),
                   st.title || ' 초기 표준 Playbook v2 기준 적재', 'system', true
            FROM standard_templates st
            WHERE NOT EXISTS (
                SELECT 1 FROM playbook_template_revisions r WHERE r.template_id = st.id
            )
            """
        )
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS playbook_feedback;")
    op.execute("DROP TABLE IF EXISTS playbook_template_revisions;")
