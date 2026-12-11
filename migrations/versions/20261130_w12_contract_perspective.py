"""W12: Contract types, perspective overlays, and clause-by-clause review persistence."""
from __future__ import annotations

import json
from alembic import op

revision = "20261130_w12_contract"
down_revision = "20261130_w11_d53_ui"
branch_labels = None
depends_on = None


def _j(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("'", "''")


def upgrade() -> None:
    # 1. Expand document_types for general terms, service/freelance, sale/supply, NDA
    op.execute("""
        INSERT INTO document_types (code, name, parent_code, default_role, opposite_role, confidence_threshold)
        VALUES
            ('terms.service', '서비스 이용약관', 'contract', 'consumer',
             '{"provider": "consumer", "consumer": "provider"}'::jsonb, 0.45),
            ('contract.service', '용역·위탁 계약서', 'contract', 'contractor',
             '{"client": "contractor", "contractor": "client"}'::jsonb, 0.45),
            ('contract.sale', '매매·공급 계약서', 'contract', 'buyer',
             '{"seller": "buyer", "buyer": "seller"}'::jsonb, 0.45),
            ('contract.nda', '비밀유지·동업 약정서', 'contract', 'recipient',
             '{"discloser": "recipient", "recipient": "discloser"}'::jsonb, 0.45)
        ON CONFLICT (code) DO UPDATE
        SET name = EXCLUDED.name,
            parent_code = EXCLUDED.parent_code,
            default_role = EXCLUDED.default_role,
            opposite_role = EXCLUDED.opposite_role,
            confidence_threshold = EXCLUDED.confidence_threshold
    """)

    # 2. Document type classification signals
    signals = [
        # terms.service
        ("terms.service", "title", "이용약관", 2.0),
        ("terms.service", "title", "서비스 약관", 2.0),
        ("terms.service", "party", "사업자", 1.2),
        ("terms.service", "party", "이용자", 1.2),
        ("terms.service", "party", "회원", 1.0),
        ("terms.service", "keyword", "청약철회", 1.2),
        ("terms.service", "keyword", "계정", 0.8),
        ("terms.service", "keyword", "서비스", 0.8),
        ("terms.service", "section", "면책", 1.0),
        ("terms.service", "section", "약관의 변경", 1.2),
        # contract.service
        ("contract.service", "title", "용역계약서", 2.2),
        ("contract.service", "title", "업무위탁계약서", 2.2),
        ("contract.service", "title", "프리랜서 계약서", 2.2),
        ("contract.service", "party", "발주자", 1.3),
        ("contract.service", "party", "수급인", 1.3),
        ("contract.service", "party", "위탁자", 1.1),
        ("contract.service", "party", "수탁자", 1.1),
        ("contract.service", "keyword", "검수", 1.2),
        ("contract.service", "keyword", "납품", 1.1),
        ("contract.service", "keyword", "지식재산권", 1.1),
        ("contract.service", "keyword", "지체상금", 1.2),
        # contract.sale
        ("contract.sale", "title", "매매계약서", 2.2),
        ("contract.sale", "title", "물품공급계약서", 2.2),
        ("contract.sale", "party", "매도인", 1.3),
        ("contract.sale", "party", "매수인", 1.3),
        ("contract.sale", "keyword", "계약금", 1.2),
        ("contract.sale", "keyword", "하자담보", 1.3),
        ("contract.sale", "keyword", "소유권 이전", 1.2),
        ("contract.sale", "keyword", "인도", 0.9),
        # contract.nda
        ("contract.nda", "title", "비밀유지약정서", 2.2),
        ("contract.nda", "title", "비밀유지계약서", 2.2),
        ("contract.nda", "party", "정보제공자", 1.3),
        ("contract.nda", "party", "정보수령자", 1.3),
        ("contract.nda", "keyword", "비밀정보", 1.4),
        ("contract.nda", "keyword", "경업금지", 1.3),
        ("contract.nda", "keyword", "위약벌", 1.1),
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

    # 3. Analysis purposes
    op.execute("""
        INSERT INTO analysis_purposes (code, label, keywords, fill_priority, domain_type_id)
        VALUES
            ('terms_review', '이용약관 불공정·면책 검토', ARRAY['약관','면책','청약철회','환불','해지'], 8, 'terms.service'),
            ('service_contract_review', '용역·위탁 대금·저작권·해지 검토', ARRAY['용역','위탁','검수','지식재산권','지체상금'], 8, 'contract.service'),
            ('sale_contract_review', '매매·공급 인도·하자·위약금 검토', ARRAY['매매','계약금','중도금','잔금','하자담보'], 8, 'contract.sale'),
            ('nda_review', '비밀유지 범위·기간·위약벌 검토', ARRAY['비밀유지','비밀정보','경업금지','NDA'], 8, 'contract.nda')
        ON CONFLICT (code) DO UPDATE
        SET label = EXCLUDED.label,
            keywords = EXCLUDED.keywords,
            domain_type_id = EXCLUDED.domain_type_id
    """)

    # 4. Analysis schemas
    schemas = [
        (
            "terms.service",
            "terms_review",
            [
                {"desc": "사업자의 고의 또는 중과실 책임 전면 면제 조항 (약관규제법 제7조 위반 소지)", "level": "critical",
                 "pattern": r"(고의|중과실|일체|어떠한\s*경우).{0,25}(책임.{0,10}(지지\s*않|면제|없)|면책)"},
                {"desc": "이용자 동의 없는 일방적 약관 변경·서비스 해지 조항", "level": "warn",
                 "pattern": r"(사전\s*통지\s*없이|일방적|임의로).{0,25}(변경|해지|중단|삭제)"},
                {"desc": "청약철회·환불 제한 또는 불가 조항 (전자상거래법 제17조 확인 필요)", "level": "critical",
                 "pattern": r"(환불|청약철회|취소).{0,20}(불가|금지|안\s*됨|할\s*수\s*없)"},
                {"desc": "사업자 본점 소재지 등 일방적 전속관할 강제", "level": "warn",
                 "pattern": r"(본점|회사\s*소재지).{0,15}(전속\s*관할|관할\s*법원)"},
            ],
            "약관의 규제에 관한 법률 및 전자상거래법 기준으로 면책, 해지, 환불, 관할 조항을 검토합니다.",
            "서비스 이용약관 관련 질문은 이용자·사업자 입장의 법적 기준을 확인하세요.",
        ),
        (
            "contract.service",
            "service_contract_review",
            [
                {"desc": "검수 기준 불명확 또는 무한 수정 요구 조항", "level": "warn",
                 "pattern": r"(발주자|갑).{0,20}(만족|승인|완료).{0,20}(때까지|한하여|지급)"},
                {"desc": "대금 지급 기한 미정 또는 과도한 유보 조항", "level": "warn",
                 "pattern": r"(대금|보수|용역비).{0,25}(유보|보류|지급하지\s*않)"},
                {"desc": "모든 지식재산권의 일방 포괄 양도 (2차적저작물작성권 포함 여부 확인)", "level": "warn",
                 "pattern": r"(저작권|지식재산권|성과물).{0,25}(모두|전부|일체).{0,15}(귀속|양도)"},
                {"desc": "상한 없는 지체상금 또는 손해배상 책임", "level": "critical",
                 "pattern": r"(지체상금|손해배상|위약벌).{0,25}(일체|전부|무제한|상한\s*없이)"},
            ],
            "용역·도급 계약에서 대금 지급, 검수 기준, 지식재산권 귀속, 지체상금 및 해지 조건을 검토합니다.",
            "용역·위탁 계약 질문은 대금, 검수, 저작권 기준을 중심으로 확인하세요.",
        ),
        (
            "contract.sale",
            "sale_contract_review",
            [
                {"desc": "계약금 몰수 또는 과도한 위약금 약정 (민법 제398조 감액 여부 확인)", "level": "warn",
                 "pattern": r"(계약금).{0,20}(몰수|반환하지\s*않|위약금)"},
                {"desc": "매도인의 하자담보책임 전면 배제 조항", "level": "critical",
                 "pattern": r"(하자담보|하자).{0,20}(책임.{0,10}(없|면제)|부담하지\s*않)"},
                {"desc": "위험부담 일방 전가 또는 인도 지연 전면 면책", "level": "warn",
                 "pattern": r"(인도|배송).{0,20}(지연|불능).{0,20}(책임.{0,10}없|면제)"},
            ],
            "매매·공급 계약에서 대금, 소유권 이전, 위험부담, 하자담보책임, 계약금 및 위약금을 검토합니다.",
            "매매·공급 계약 질문은 인도·하자담보·계약금 규정을 확인하세요.",
        ),
        (
            "contract.nda",
            "nda_review",
            [
                {"desc": "이미 공개된 정보까지 비밀정보로 포괄 지정", "level": "warn",
                 "pattern": r"(공지|공개|제3자).{0,20}(여부.{0,10}불문|포함).{0,20}(비밀)"},
                {"desc": "무기한 또는 과도한 비밀유지·경업금지 기간", "level": "critical",
                 "pattern": r"(영구|무기한|기간\s*제한\s*없이).{0,20}(비밀|경업|금지)"},
                {"desc": "과도한 정액 위약벌 약정", "level": "warn",
                 "pattern": r"(위약벌|손해배상).{0,20}(배|배액|최소\s*\d+억)"},
            ],
            "비밀유지 약정의 비밀정보 범위, 예외 사유, 존속기간, 경업금지, 위약벌 적정성을 검토합니다.",
            "비밀유지 약정은 범위·기간·예외 조항을 우선 확인하세요.",
        ),
    ]
    for dt, pc, patterns, pt, qnote in schemas:
        op.execute(f"""
            INSERT INTO analysis_schemas
                (document_type_id, purpose_code, risk_patterns, prompt_template, question_reusable, question_mode_note)
            VALUES ('{dt}', '{pc}', '{_j(patterns)}'::jsonb, '{pt}', true, '{qnote}')
            ON CONFLICT (document_type_id, purpose_code) DO UPDATE
            SET risk_patterns = EXCLUDED.risk_patterns,
                prompt_template = EXCLUDED.prompt_template,
                question_reusable = EXCLUDED.question_reusable,
                question_mode_note = EXCLUDED.question_mode_note
        """)

    # 5. Role overlays for new types + missing contract.loan overlays
    overlays = [
        ("terms.service", "terms_review", "consumer",
         [{"desc": "이용자에게 불리한 자동 갱신·해지 제한", "level": "warn", "pattern": r"(자동\s*갱신|해지\s*제한|탈퇴\s*불가)"}],
         "이용자 입장에서는 사업자 면책, 환불/청약철회 제한, 일방 변경, 자동 갱신·관할 조항을 우선 점검하세요."),
        ("terms.service", "terms_review", "provider",
         [{"desc": "고의·중과실 면책 시 약관 무효 위험(약관규제법 제7조)", "level": "critical", "pattern": r"(고의|중과실).{0,20}(면책|책임.{0,10}없)"}],
         "사업자 입장에서는 강행규정 위반으로 약관 조항 자체가 무효가 되지 않도록 예외와 통지 절차를 확인하세요."),
        ("contract.service", "service_contract_review", "contractor",
         [{"desc": "무상 추가 수정 및 지식재산권 포괄 귀속 위험", "level": "warn", "pattern": r"(무상|추가\s*비용\s*없이|포괄).{0,20}(수정|양도|귀속)"}],
         "수급인(프리랜서) 입장에서는 검수 완료 간주 기간, 대금 지급일, 지체상금 상한, 저작권 귀속 범위를 확인하세요."),
        ("contract.service", "service_contract_review", "client",
         [{"desc": "지식재산권·납품 지연 시 제재 미비 여부 확인", "level": "info", "pattern": r"(지식재산권|납품|비밀유지)"}],
         "발주자 입장에서는 산출물 범위·검수 기준, 지식재산권 확보, 하도급 제한 및 하자 보수 기간을 확인하세요."),
        ("contract.sale", "sale_contract_review", "buyer",
         [{"desc": "하자담보책임 배제 및 대금 선지급 위험", "level": "critical", "pattern": r"(하자).{0,20}(면책|책임\s*없)"}],
         "매수인 입장에서는 목적물 검수·하자담보 기간, 인도 지연 시 해제권 및 계약금 반환 조건을 확인하세요."),
        ("contract.sale", "sale_contract_review", "seller",
         [{"desc": "대금 미지급 시 소유권 유보·해제 조항 확인", "level": "info", "pattern": r"(지연손해금|소유권\s*유보|해제)"}],
         "매도인 입장에서는 대금 지급 기한·지연이자, 소유권 이전 시점과 위험부담 이전 시점을 확인하세요."),
        ("contract.nda", "nda_review", "recipient",
         [{"desc": "공지 정보 예외 누락 및 과도한 경업금지", "level": "critical", "pattern": r"(경업\s*금지|영구)"}],
         "정보수령자 입장에서는 비밀정보 예외(공지·독자개발) 조항과 존속기간 상한, 위약벌 과다 여부를 확인하세요."),
        ("contract.nda", "nda_review", "discloser",
         [{"desc": "반환·파기 의무 및 제3자 제공 금지 확인", "level": "info", "pattern": r"(파기|반환|목적\s*외\s*사용)"}],
         "정보제공자 입장에서는 목적 외 사용 금지, 계약 종료 시 자료 파기·반환 의무 및 손해배상 근거를 확인하세요."),
        ("contract.loan", "interest_overdue", "borrower",
         [{"desc": "선이자 공제 또는 법정 최고이자율(연 20%) 초과 여부 확인", "level": "critical", "pattern": r"(선이자|공제|연\s*[2-9]\d\s*%|월\s*[2-9]\s*%)"}],
         "채무자 입장에서는 이자제한법·대부업법 최고이자율, 선이자 원본 산정, 기한이익 상실 통지 요건을 확인하세요."),
        ("contract.loan", "interest_overdue", "lender",
         [{"desc": "기한이익 상실 사유 및 담보·변제 충당 순서 확인", "level": "info", "pattern": r"(기한이익|변제\s*충당|연체\s*이자)"}],
         "채권자 입장에서는 최고이자율 한도 준수 여부와 변제기·연체이자율·기한이익 상실 통지 절차를 확인하세요."),
    ]
    for dt, pc, role, patterns, prompt in overlays:
        op.execute(f"""
            INSERT INTO role_overlays (document_type_id, purpose_code, role, extra_risk_patterns, extra_prompt)
            VALUES ('{dt}', '{pc}', '{role}', '{_j(patterns)}'::jsonb, '{prompt}')
            ON CONFLICT (document_type_id, purpose_code, role) DO UPDATE
            SET extra_risk_patterns = EXCLUDED.extra_risk_patterns,
                extra_prompt = EXCLUDED.extra_prompt
        """)

    # 6. Clause-by-clause review persistence table
    op.execute("""
        CREATE TABLE IF NOT EXISTS contract_clause_reviews (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            analysis_id bigint REFERENCES analyses(id) ON DELETE CASCADE,
            session_id uuid,
            document_hash text NOT NULL,
            evaluated_role text NOT NULL,
            clause_index integer NOT NULL,
            clause_title text NOT NULL,
            clause_text text NOT NULL,
            char_start integer NOT NULL DEFAULT 0,
            char_end integer NOT NULL DEFAULT 0,
            verdict text NOT NULL CHECK (verdict IN ('risk_high', 'caution', 'clear')),
            summary_ko text NOT NULL,
            revision_hint text,
            evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_clause_reviews_analysis_role
        ON contract_clause_reviews (analysis_id, evaluated_role, clause_index)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_clause_reviews_session_doc
        ON contract_clause_reviews (session_id, document_hash, evaluated_role)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS contract_clause_reviews")
    for dt, pc, role in (
        ("contract.loan", "interest_overdue", "borrower"),
        ("contract.loan", "interest_overdue", "lender"),
    ):
        op.execute(f"DELETE FROM role_overlays WHERE document_type_id='{dt}' AND purpose_code='{pc}' AND role='{role}'")
    for dt in ("terms.service", "contract.service", "contract.sale", "contract.nda"):
        op.execute(f"DELETE FROM role_overlays WHERE document_type_id='{dt}'")
        op.execute(f"DELETE FROM analysis_schemas WHERE document_type_id='{dt}'")
    for pc in ("terms_review", "service_contract_review", "sale_contract_review", "nda_review"):
        op.execute(f"DELETE FROM analysis_purposes WHERE code='{pc}'")
    for dt in ("terms.service", "contract.service", "contract.sale", "contract.nda"):
        op.execute(f"DELETE FROM document_types WHERE code='{dt}'")
