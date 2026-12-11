"""W11 D53: UI life domains, situation example chips, domain threshold, and UI labels."""
from __future__ import annotations

from alembic import op

revision = "20261130_w11_d53_ui"
down_revision = "20261130_w10_turn_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ui_life_domains (
            code varchar(24) PRIMARY KEY,
            label_ko text NOT NULL,
            subtitle text NOT NULL,
            entry_kind varchar(16) NOT NULL DEFAULT 'question' CHECK (entry_kind IN ('question', 'document')),
            internal_domains varchar(16)[] NOT NULL DEFAULT '{}',
            sort_order smallint NOT NULL DEFAULT 10,
            wave_ready boolean NOT NULL DEFAULT false,
            content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft', 'confirmed')),
            confirmed_by text,
            confirmed_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE ui_situation_examples (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            life_domain_code varchar(24) NOT NULL REFERENCES ui_life_domains(code) ON DELETE CASCADE,
            label_ko text NOT NULL,
            prompt_text text NOT NULL,
            sort_order smallint NOT NULL DEFAULT 10,
            is_active boolean NOT NULL DEFAULT true,
            content_status varchar(10) NOT NULL DEFAULT 'draft' CHECK (content_status IN ('draft', 'confirmed')),
            confirmed_by text,
            confirmed_at timestamptz,
            UNIQUE (life_domain_code, label_ko)
        )
    """)

    op.execute("""
        INSERT INTO ui_life_domains (code, label_ko, subtitle, entry_kind, internal_domains, sort_order, wave_ready, content_status)
        VALUES
            ('home_housing', '집·임대차', '전세·월세·계약 갱신·보증금·수리·퇴거', 'question', ARRAY['real_estate']::varchar(16)[], 1, true, 'draft'),
            ('home_work', '일·근로', '고용·해고·임금·퇴직금·근로계약', 'question', ARRAY['labor']::varchar(16)[], 2, true, 'draft'),
            ('home_money', '돈·거래', '빌려주기·빌리기·보증·채권추심·할부', 'question', ARRAY['finance']::varchar(16)[], 3, true, 'draft'),
            ('home_consumer', '물건·소비', '온라인 구매·중고거래·구독·환불·AS', 'question', ARRAY['consumer']::varchar(16)[], 4, true, 'draft'),
            ('home_family', '가족·상속', '혼인·이혼·상속·양육', 'question', ARRAY['family']::varchar(16)[], 5, true, 'draft'),
            ('home_document', '계약서·약관', '문서 입력 — 어떤 계약이든 여기로', 'document', ARRAY['real_estate','labor','finance','consumer','civil','other']::varchar(16)[], 6, true, 'draft')
        ON CONFLICT (code) DO NOTHING
    """)

    op.execute("""
        INSERT INTO ui_situation_examples (life_domain_code, label_ko, prompt_text, sort_order, is_active, content_status)
        VALUES
            ('home_housing', '보증금 미반환', '임대차 계약이 끝났는데 집주인이 보증금을 돌려주지 않고 있습니다. 어떤 규정부터 확인해야 하나요?', 1, true, 'draft'),
            ('home_housing', '주택 대항력', '전입신고와 주택 인도를 마쳤는데 집주인이 바뀌었습니다. 기존 계약을 주장할 수 있는지 확인하고 싶습니다.', 2, true, 'draft'),
            ('home_work', '퇴직금 미지급', '회사에서 퇴직한 지 14일이 지났는데 아직 퇴직금을 받지 못했습니다. 지급 기한과 확인 사항을 알려주세요.', 1, true, 'draft'),
            ('home_work', '부당해고·임금', '정당한 이유 없이 해고 통보를 받았고 지난달 월급도 아직 지급되지 않았습니다.', 2, true, 'draft'),
            ('home_money', '선이자·최고이자', '돈을 빌리면서 이자를 먼저 공제하고 적은 금액을 받았습니다. 이자 제한 기준을 어떻게 확인하나요?', 1, true, 'draft'),
            ('home_money', '채권추심 연락', '대부업체 채권추심 담당자가 소속과 이름을 밝히지 않고 상환을 독촉합니다.', 2, true, 'draft'),
            ('home_consumer', '온라인 환불·청약철회', '온라인 쇼핑몰에서 구입한 물건을 어제 배송받았는데 오늘 주문을 취소하고 환불받을 수 있나요?', 1, true, 'draft'),
            ('home_consumer', '휴업 중 반품 거부', '업체가 휴업 기간이라며 청약철회 접수를 거절하고 있습니다.', 2, true, 'draft'),
            ('home_family', '이혼·재산분할', '이혼 절차에서 재산분할과 양육비 기준을 확인하려면 어떤 자료를 준비해야 하나요?', 1, true, 'draft'),
            ('home_family', '유증·상속재산 목록', '유언으로 특정 재산을 유증받았는데 상속재산 목록 확인을 요청할 수 있나요?', 2, true, 'draft'),
            ('home_document', '계약서·약관 검토', '첨부한 계약서에서 해지 조건, 위약금, 보증금 반환 관련 유의 조항을 검토해 주세요.', 1, true, 'draft')
        ON CONFLICT (life_domain_code, label_ko) DO NOTHING
    """)

    op.execute("""
        INSERT INTO engine_parameters (key, value_json, note)
        VALUES ('domain_confirm_threshold', '0.65'::jsonb, '영역 판별 확신도에 따른 비차단 되묻기 기준 (D53 원칙 9)')
        ON CONFLICT (key) DO UPDATE SET value_json=EXCLUDED.value_json, note=EXCLUDED.note, updated_at=now()
    """)

    labels = (
        ("service_promise_short", "w11_ui", "사실관계를 바탕으로 관련 규정을 찾는 법률 정보 안내 서비스입니다. 법률 자문·결과 예측을 제공하지 않습니다."),
        ("service_promise_detail", "w11_ui", "입력한 질문과 문서는 관련 법령·판례·생활법령 API 근거를 확인하는 참고 용도로만 쓰이며, 구체적인 사건 판단과 기한 계산은 전문가 확인이 필요합니다."),
        ("understood_panel_title", "w11_ui", "시스템이 이해한 내용"),
        ("domain_confirm_prompt", "w11_ui", "이 사안은 {label} 상황으로 보았습니다. 다른 상황인가요?"),
        ("basis_toggle_open", "w11_ui", "법령·판례 근거 자세히 보기"),
        ("basis_toggle_close", "w11_ui", "근거 접기"),
        ("empty_perspective_notice", "w11_ui", "이 입장에서는 바로 연결된 쟁점 카드가 확인되지 않았습니다."),
        ("explanation_aid_title", "w11_ui", "관련 법령 해설·참고 설명"),
        ("readonly_snapshot_notice", "w11_ui", "이전 턴의 읽기 전용 스냅샷 결과입니다."),
    )
    for code, grp, txt in labels:
        op.execute(f"""
            INSERT INTO ui_labels (code, group_name, text_ko, content_status)
            VALUES ('{code}', '{grp}', '{txt}', 'draft')
            ON CONFLICT (code) DO UPDATE SET text_ko=EXCLUDED.text_ko, group_name=EXCLUDED.group_name
        """)


def downgrade():
    op.execute("DELETE FROM ui_labels WHERE group_name='w11_ui'")
    op.execute("DELETE FROM engine_parameters WHERE key='domain_confirm_threshold'")
    op.drop_table("ui_situation_examples")
    op.drop_table("ui_life_domains")
