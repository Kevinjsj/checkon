"""Register 90 initial retrieval terms for the three supported domains."""

from migrations.v12_seed_source import execute

revision = "20261128_v12_legal_entities"
down_revision = "20261128_v12_seed_data_v12"
branch_labels = None
depends_on = None

TERMS = {
    ("lease", "deposit_return"): """
보증금|전세보증금|임차보증금
임대인|집주인|임대차 임대인
임차인|세입자|입주 세입자
대항력|임차권 대항력
우선변제권|우선 변제권
확정일자|확정 일자
전입신고|전입 신고
임차권등기|임차권 등기
보증금 공제|보증금 차감
전세보증보험|전세보증금 반환보증
""",
    ("lease", "lease_termination"): """
차임|월세|임대료
계약갱신요구권|갱신요구권|계약 갱신 청구
묵시적 갱신|자동 갱신
중도해지|중도 해지|중도퇴거
해지통고|해지 통지
계약 만료|기간 만료|임대차 종료
임대차기간|임대차 기간|임대 기간
목적물 인도|명도|집 인도
위약금|위약벌
전대차|전대 계약
""",
    ("lease", "restoration"): """
원상복구|원상회복
통상손모|통상 마모|자연 마모
수선의무|수선 책임|수리 의무
하자|하자 보수|시설 하자
누수|물샘|천장 누수
청소비|퇴거 청소비
도배|벽지 교체
장판|바닥재 교체
시설물 인수|시설 인계
특약사항|계약 특약|특별약정
""",
    ("employment", "severance"): """
퇴직금|퇴직급여|퇴직 수당
계속근로기간|근속기간|재직기간
평균임금|평균 임금
퇴직연금|퇴직 연금
중간정산|퇴직금 중간 정산
퇴직급여제도|퇴직 급여 제도
퇴직소득|퇴직소득금액
근로개시일|입사일|근무 시작일
퇴직일|퇴사일|퇴직 날짜
개인형퇴직연금|IRP
""",
    ("employment", "wage_hours"): """
임금|월급|급여
통상임금|통상 임금
임금체불|체불임금|월급 미지급
최저임금|최저 시급
근로시간|근무시간|노동시간
연장근로|연장 근무|초과 근무
야간근로|야간근무|심야 근무
휴일근로|휴일 근무
휴게시간|휴식시간
주휴수당|주휴 수당
""",
    ("employment", "dismissal"): """
해고|근로계약 해지
부당해고|부당 해고
해고예고|해고 사전 통지
해고예고수당|해고 예고 수당
권고사직|퇴직 권고
징계|징계 처분
정리해고|경영상 해고
근로자|노동자|직원
시용|수습근로|수습기간
구제신청|부당해고 구제 신청
""",
    ("loan", "interest_overdue"): """
이자|이자율|대출이자
연체|연체료|지연손해금
법정이율|법정 이율
최고이자율|법정최고금리
약정이율|약정 이자율
복리|복리 이자
단리|단리 이자
선이자|선취 이자
연체기간|연체 기간
연체이율|연체 금리
""",
    ("loan", "repayment"): """
원금|대여 원금|차용 원금
상환|변제|빚 갚기
만기|만기일|상환 기한
분할상환|할부 상환
일시상환|만기 일시 상환
변제충당|변제 충당
기한의 이익|기한 이익
차용증|금전소비대차계약서
채무자|차주|돈을 빌린 사람
채권자|대주|돈을 빌려준 사람
""",
    ("loan", "recovery"): """
지급명령|독촉 절차
내용증명|내용 증명 우편
소액심판|소액사건|소액소송
가압류|채권 가압류
강제집행|채권 집행
집행권원|집행 권원
대여금청구|대여금 반환 청구
채무승인|채무 승인
소멸시효|채권 시효
채권추심|채권 회수|추심
""",
}


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def upgrade():
    values = []
    for (domain, purpose), block in TERMS.items():
        for line in block.strip().splitlines():
            canonical, *synonyms = line.split("|")
            synonym_array = "ARRAY[" + ",".join(map(literal, synonyms)) + "]"
            row = f"({literal(canonical)},{synonym_array},{literal(purpose)},'contract.{domain}')"
            values.append(row)
    execute("CREATE TABLE seed_legal_entities_imported(canonical text PRIMARY KEY, original jsonb NOT NULL)")
    execute("""WITH inserted AS (INSERT INTO legal_entities (canonical,synonyms,related_purpose,related_type)
        VALUES """ + ",".join(values) + """ ON CONFLICT DO NOTHING RETURNING *)
        INSERT INTO seed_legal_entities_imported SELECT canonical, to_jsonb(inserted) FROM inserted""")


def downgrade():
    execute("""DELETE FROM legal_entities e USING seed_legal_entities_imported a
        WHERE e.canonical=a.canonical AND to_jsonb(e)=a.original""")
    execute("DROP TABLE seed_legal_entities_imported")

