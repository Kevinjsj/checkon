"""Issue discovery policy and controlled vocabulary seeds."""
from alembic import op
from sqlalchemy import text

revision = "20261129_issue_seeds"
down_revision = "20261129_issue_m4_session"
branch_labels = None
depends_on = None

DOMAINS = [('civil', '민사·계약'), ('criminal', '형사'), ('tax', '세금'), ('admin', '행정'), ('family', '가사'), ('labor', '근로'), ('real_estate', '부동산·임대차'), ('consumer', '소비자'), ('finance', '금융·채권채무'), ('other', '기타')]
ACTIONS = [('계약·합의', 'agree', '합의·약정', '합의하거나 약정함'), ('계약·합의', 'promise', '약속·확약', '일방이 약속·확약함'), ('계약·합의', 'sign_contract', '계약 체결', '계약을 체결함'), ('계약·합의', 'amend_contract', '계약·조건 변경', '계약 내용·조건을 변경함'), ('계약·합의', 'renew_contract', '갱신·연장', '계약을 갱신·연장함'), ('계약·합의', 'terminate', '종료·해지·해제·해고·퇴사', '계약·관계를 종료하는 의사표시나 조치'), ('계약·합의', 'withdraw', '의사표시 철회·취소', '의사표시를 철회·취소함'), ('계약·합의', 'term', '조건·의무·권리 서술', '문서가 정한 조건·의무·권리를 서술함'), ('이행·금전', 'perform', '이행·수행', '의무·약속을 이행하거나 수행함'), ('이행·금전', 'pay', '지급·납부·송금', '금전을 지급·납부·송금함'), ('이행·금전', 'demand', '지급·이행 요구·청구', '지급이나 이행을 요구·청구함'), ('이행·금전', 'refuse', '요구·신청 거절', '요구나 신청을 거절함'), ('이행·금전', 'provide', '제공·교부·인도', '물건·서비스·서류를 제공·교부·인도함'), ('이행·금전', 'return', '반환·환급', '받은 것을 돌려줌·환급함'), ('이행·금전', 'receive', '수령·수취', '금전·물건을 받음'), ('의사소통', 'notify', '통지·고지', '통지·고지함(보내는 쪽)'), ('의사소통', 'receive_notice', '통지·고지를 받음', '통지·고지를 받음(받는 쪽)'), ('의사소통', 'request', '요청·신청', '금전 청구 외의 요청·신청'), ('의사소통', 'say_threat', '해악을 알리는 발언', '해악을 알리는 발언을 함'), ('의사소통', 'misstate', '사실과 다르다고 주장되는 설명·표시', '사실과 다르다고 주장되는 설명·표시를 함'), ('의사소통', 'disclose', '정보 공개·제공·유출', '정보를 공개·제공하거나 유출함'), ('신체·재산', 'use_force', '유형력 행사', '신체에 대한 유형력을 행사함'), ('신체·재산', 'injure', '신체 피해 발생', '신체 피해가 발생함'), ('신체·재산', 'damage_property', '재물 훼손·손괴', '재물을 훼손·손괴함'), ('신체·재산', 'take_property', '재물을 가져감·점유 이전', '재물을 가져가거나 점유가 옮겨짐'), ('신체·재산', 'occupy', '점유·사용·거주', '점유·사용·거주 중임'), ('신체·재산', 'vacate', '인도·퇴거·이전', '인도·퇴거·이사함'), ('신체·재산', 'incident', '사고·사건 발생', '사고·사건이 발생함'), ('근로', 'work', '근로·용역 제공', '근로·용역을 제공함'), ('기관·절차', 'submit', '신고·제출·접수', '서류를 신고·제출·접수함'), ('기관·절차', 'report', '신고·고소·민원 제기', '기관에 신고·고소·민원을 제기함'), ('기관·절차', 'file_claim', '소 제기·신청·불복·이의 제기', '법원·기관에 소·신청·불복·이의를 제기함'), ('기관·절차', 'receive_official', '공적 문서·소환 수령', '공적 문서·소환장·고지서를 받음'), ('기관·절차', 'impose', '기관의 처분·부과·제재·결정', '기관이 처분·부과·제재·결정을 함'), ('기관·절차', 'investigate', '조사·검사·수사·체포·구금', '기관이 조사·검사·수사·체포·구금을 함'), ('상태·기타', 'state', '상태·관계·보유 서술', '상태·관계·보유 사실을 서술함'), ('상태·기타', 'other', '기타', '위에 해당하지 않는 행위(원문 동사 필수 기록)')]
PARAMETERS = [('core_cards_max', '5', '펼침 카드 상한'), ('folded_cards_max', '5', '관련 규정 안내(접힘) 상한'), ('fact_chips_visible', '8', '카드당 사실 칩 표시 수'), ('precedent_examples_max', '3', '카드당 판례 예시 수'), ('quote_display_max_chars', '500', '인용 표시 접기 기준 글자 수'), ('clarify_max_per_turn', '3', '한 턴 되묻기 상한'), ('relevance_topk', '10', '근거 검색 후보 상위 k'), ('relevance_judge_max', '5', '턴당 관련성 판정 호출 상한'), ('crosscheck_add_max', '3', '교차 비교로 추가하는 후보 상한'), ('doc_term_facts_max', '20', '문서 모드 term 사실 추출 상한'), ('extract_window_sentences', '40', '사실 추출 1회 호출의 문장 수'), ('extract_consistency_enabled', 'true', '일관성 재추출 사용'), ('queue_summary_skip_depth', '3', '이 길이 이상 대기 시 요약·교차 비교 생략'), ('verify_tuning_max_rounds', '3', '검증기 튜닝 최대 회전'), ('law_rule_severity_map', '{"penalty": 3, "deadline": 2, "remedy": 2, "duty": 1}', '법령 조문 태그별 심각도'), ('catalog_wave_order', '["labor", "real_estate", "consumer", "finance", "criminal", "tax", "admin", "civil", "family", "other"]', '카탈로그 구축 영역 순서'), ('response_time_target_sec', 'null', '응답 시간 목표'), ('sensitive_retention_days', 'null', '민감 영역 보존 일수'), ('audit_sample_size', 'null', '사후 감사 표본 크기')]


def upgrade():
    connection = op.get_bind()
    for code, name in DOMAINS:
        connection.execute(text("INSERT INTO legal_domains(code,name) VALUES (:code,:name)"),
                           dict(code=code, name=name))
        connection.execute(text("""INSERT INTO domain_policies
            (domain_code,forbid_amount_calc,force_expert_link,is_sensitive)
            VALUES (:code,:amount,:expert,:sensitive)"""),
            dict(code=code, amount=code == "tax", expert=code == "criminal",
                 sensitive=code in {"criminal", "family"}))
    for group, code, label, description in ACTIONS:
        cues = [part for part in label.split("·") if part]
        connection.execute(text("""INSERT INTO fact_action_types
            (code,group_name,name,label_ko,description,introduced_revision,verb_cues)
            VALUES (:code,:group,:name,:label,:description,:revision,CAST(:cues AS text[]))"""),
            dict(group=group, code=code, name=code, label=label, description=description,
                 revision=revision, cues=cues))
    for key, value, note in PARAMETERS:
        connection.execute(text("""INSERT INTO engine_parameters(key,value_json,note)
            VALUES (:key,CAST(:value AS jsonb),:note)"""), dict(key=key,value=value,note=note))
    op.execute("""INSERT INTO feature_flags(key,enabled) VALUES
        ('issue_discovery_enabled',false),('deadline_calc_enabled',false),('crosscheck_enabled',true)""")
    op.execute("""INSERT INTO source_policy(source_type,collection_method) VALUES
        ('law',''),('prec',''),('easylaw','api'),('easylaw','pdf')""")
    op.execute("""INSERT INTO coverage_profile(source_type,as_of_date,known_gaps,display_text) VALUES
        ('law','2026-11-23',ARRAY['과거 시행본','별표'],'사건 시점에 적용될 법령은 별도로 확인해야 합니다.'),
        ('prec',NULL,ARRAY['일부 판례 미적재','선고일 결측'],'판례는 일부만 포함됩니다.'),
        ('easylaw',NULL,ARRAY['경로별 수록 범위 차이'],'생활법령 해설은 보조 자료입니다.'),
        ('none',NULL,ARRAY['행정규칙','법령해석례','조세심판','헌재결정례'],'일부 자료 유형은 수록 범위 밖입니다.')""")
    op.execute("""INSERT INTO disclaimer_templates(code,body) VALUES
        ('default','법률 정보를 제공합니다. 사실관계에 따라 판단이 달라질 수 있습니다.')""")
    op.execute("""INSERT INTO ui_labels(code,group_name,text_ko) VALUES
        ('affirmed','polarity','단정'),('negated','polarity','부정'),
        ('hypothetical','polarity','가정'),('asked','polarity','질문'),
        ('attr_self','attribution','본인 진술'),('document','attribution','문서'),
        ('attr_counterparty','attribution','상대방 주장'),('third','attribution','제3자'),
        ('stated','certainty','명시됨'),('inferred','certainty','추론됨'),
        ('self','role','본인'),('counterparty','role','상대방'),('authority','role','기관'),
        ('both','role','양쪽'),
        ('deadline_not_computed','notice','기한은 인용된 규정에서 확인해 주세요.'),
        ('law_version_may_differ','notice','사건 당시 적용 법령을 별도로 확인해 주세요.'),
        ('appendix_not_included','notice','별표는 검색 범위에 포함되지 않습니다.'),
        ('prec_date_missing','notice','선고일 확인이 필요합니다.'),
        ('old_law_marked','notice','판례에 인용된 법령의 적용 시점을 확인해 주세요.'),
        ('admin_interpretation_not_included','notice','행정 해석은 검색 범위에 포함되지 않습니다.'),
        ('source_partial','notice','일부 법률 자료만 검색됩니다.')""")
    op.execute("""CREATE VIEW v_content_readiness AS
        SELECT 'coverage_profile' AS source,source_type AS item FROM coverage_profile WHERE content_status='draft'
        UNION ALL SELECT 'domain_policies',domain_code FROM domain_policies WHERE content_status='draft'
        UNION ALL SELECT 'disclaimer_templates',code FROM disclaimer_templates WHERE content_status='draft'
        UNION ALL SELECT 'ui_labels',code FROM ui_labels WHERE content_status='draft'
        UNION ALL SELECT 'emergency_cues',id::text FROM emergency_cues WHERE content_status='draft'
        UNION ALL SELECT 'expert_resources',id::text FROM expert_resources
        WHERE verified_by IS NULL OR verified_at IS NULL""")


def downgrade():
    op.execute("DROP VIEW v_content_readiness")
    connection = op.get_bind()
    for code, _ in DOMAINS:
        connection.execute(text("DELETE FROM domain_policies WHERE domain_code=:code"), {"code":code})
        connection.execute(text("DELETE FROM legal_domains WHERE code=:code"), {"code":code})
    connection.execute(text("DELETE FROM fact_action_types WHERE introduced_revision=:revision"), {"revision":revision})
    for key, _, _ in PARAMETERS:
        connection.execute(text("DELETE FROM engine_parameters WHERE key=:key"), {"key":key})
    op.execute("DELETE FROM feature_flags WHERE key IN ('issue_discovery_enabled','deadline_calc_enabled','crosscheck_enabled')")
    op.execute("DELETE FROM source_policy WHERE (source_type,collection_method) IN (('law',''),('prec',''),('easylaw','api'),('easylaw','pdf'))")
    op.execute("DELETE FROM coverage_profile WHERE source_type IN ('law','prec','easylaw','none')")
    op.execute("DELETE FROM disclaimer_templates WHERE code='default'")
    op.execute("""DELETE FROM ui_labels WHERE code IN (
        'affirmed','negated','hypothetical','asked','attr_self','document','attr_counterparty',
        'third','stated','inferred','self','counterparty','authority','both',
        'deadline_not_computed','law_version_may_differ','appendix_not_included',
        'prec_date_missing','old_law_marked','admin_interpretation_not_included','source_partial')""")
