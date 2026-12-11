# Gravity 개발 지시서 v6: 운영 적용 + 잔여 검증 전량 (자동 승인 도달)

```text
작성일: 2026-11-26
기준: 통합 문서 v1.0, gravity-v5-implementation.md
목표: v5 보고서의 미실행 1건(운영 DB 적용)과 sample 3건을 전부 full로 올려
      G1~G4 전 항목 coverage=full + 통과 → 자동 승인(D23) 발동까지 완료한다.
전제: v5에서 시드·생활법령·개체 사전·회귀·원천 해시는 이미 full 통과.
      이번 지시서는 "운영 적용 + 잔여 sample 해소"만 다룬다.
```

## 0. v5 잔여 항목 (이번 지시 범위)

```text
[미실행] 운영 DB 적용: 백업 → upgrade → 재시작 → 운영 스모크        → A장
[sample] 시드 의존 시나리오 S2·S4·S5·S7·S10 전체 실행               → B장
[sample] S13 실제 Qwen 응답 경로 재검증                              → C장
[sample] 개체 사전 실제 질문 말뭉치 적중률 측정                      → D장
[마무리] G1~G4 전 항목 coverage 확인 → 자동 승인 판정                → E장
```

## A. 운영 DB 적용 (스크립트 포함)

### A-1. 사전 확인

```text
- 운영 DB 접속 정보·버전(PostgreSQL 15+) 확인
- 현재 alembic current 기록 (적용 전 상태 증명용)
- 디스크 여유 확인 (백업 + WAL 여유분)
- 서비스 중단 허용 시간 확인 (재시작 포함 수 분)
```

### A-2. 적용 스크립트 (scripts/ops_apply_v12.sh 신규)

```bash
#!/usr/bin/env bash
# 운영 적용 스크립트 — v5 잔여: 시드·생활법령·개체사전 리비전 운영 반영
# 사용법: bash scripts/ops_apply_v12.sh
# 전제: .env에 운영 DB 접속정보(DATABASE_URL)와 APP_* 환경변수가 설정되어 있다.
set -euo pipefail

STAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="backups"
LOG_DIR="logs/ops"
mkdir -p "$BACKUP_DIR" "$LOG_DIR"
LOG="$LOG_DIR/apply_$STAMP.log"
exec > >(tee -a "$LOG") 2>&1

echo "[1/8] 적용 전 상태 기록"
alembic current | tee "$BACKUP_DIR/alembic_before_$STAMP.txt"

echo "[2/8] 운영 DB 백업 (pg_dump 커스텀 포맷)"
# DATABASE_URL에서 DB명 추출 (접속정보는 로그에 출력하지 않는다)
pg_dump "$DATABASE_URL" -Fc -f "$BACKUP_DIR/pre_v12_easylaw_$STAMP.dump"
ls -lh "$BACKUP_DIR/pre_v12_easylaw_$STAMP.dump"

echo "[3/8] 백업 무결성 확인 (목록 조회 가능 여부)"
pg_restore --list "$BACKUP_DIR/pre_v12_easylaw_$STAMP.dump" > /dev/null
echo "백업 검증 OK"

echo "[4/8] 스키마 마이그레이션 적용"
alembic upgrade head
alembic current

echo "[5/8] 생활법령 운영 DB 적재 (이미 확보한 전체 자료 기준)"
# v5에서 확보한 정규화 내보내기를 운영 DB에 적재. --apply가 실제 적재 플래그.
python -m paper_company.ingest.easylaw data/legal_work/easylaw/442317ff606142bf9332bbf03ea2fa4a/export.repaired.json \
  --complete-domain lease --complete-domain employment --complete-domain loan --apply

echo "[6/8] 적재 검증 쿼리"
python scripts/verify_ops_v12.py   # 아래 A-4 참고

echo "[7/8] 서비스 재시작 (API·워커·웹 같은 버전)"
# 환경에 맞는 프로세스 관리자로 재시작. 예시(실제 배포 방식에 맞게 수정):
# systemctl restart paper-api paper-worker paper-web
echo "재시작 명령은 배포 방식에 맞게 실행할 것 (수동 확인 항목)"

echo "[8/8] 운영 스모크"
python scripts/smoke_ops_v12.py    # 아래 A-5 참고

echo "완료. 롤백이 필요하면:"
echo "  데이터: alembic downgrade 20261127_v12_retention"
echo "  전체:   서비스 중지 → pg_restore 백업본 → 재시작"
```

```text
주의:
- pg_dump/restore는 psql 직접 데이터 조작이 아니라 백업·복구 도구이므로 허용한다.
- 데이터 INSERT는 전부 Alembic 리비전과 적재기(--apply)를 통해서만 이뤄진다.
- 스크립트는 실패 시 즉시 중단(set -e)하고, 로그에 키 값이 남지 않도록 한다.
```

### A-3. 운영 적재 검증 스크립트 (scripts/verify_ops_v12.py)

```text
다음을 조회해 기대치와 대조하고, 하나라도 다르면 exit 1:
  - alembic current == 20261128_v12_easylaw_runs
  - 시드: 유형4 / 신호45 / 목적11 / 스키마13 / 오버레이4 / 정책3 / 보존5
  - risk_review·common_info domain_type_id NULL
  - v_question_schema_resolver 조회 (자동매핑 9 + 공통 1)
  - 생활법령: source_type='easylaw' 문서 1,259 / 구간 2,559
  - legal_entities 90
  - 만료 함수 존재, 지표 뷰 5개 조회 가능
결과는 표(기대 vs 실제)로 stdout 출력 + 로그 파일 기록
```

### A-4. 운영 스모크 스크립트 (scripts/smoke_ops_v12.py)

```text
운영 API에 실제 요청 3건:
  S1  "도와줘"           → common_info + both 폴백, fallback_level=3
  S9  "퇴직금 받을 수 있나?" → 근로 도메인 스키마, 패턴 미실행, fallback_level=2,
                            easylaw 인용 포함 + "생활법령 해설" 라벨 확인
  S8  (dev에서 INSERT한 신규 유형이 운영에도 있다면) 유형 추정 동작 확인
각 응답의 HTTP 상태·라우팅 키·fallback_level·소스 라벨을 검사해
하나라도 기대와 다르면 exit 1. 결과는 로그 기록.
```

### A-5. 롤백 절차 (스크립트에 주석으로 포함, 별도 문서화도 가능)

```text
데이터만 롤백: alembic downgrade 20261127_v12_retention
  → 시드·개체사전 리비전 제거. 생활법령 chunk는 run 단위 비활성 처리.
전체 복원: 서비스 중지 → pg_restore 백업본 → 재시작
금지: TRUNCATE CASCADE, stamp, 운영 DB psql 직접 UPDATE/DELETE
```

## B. 시드 의존 시나리오 전체 실행 (sample → full)

```text
v5에서 S1·S8·S9는 확인했으므로, 아래 5개를 전체 실행 기록표(입력·기대·실제·판정)로 남긴다:
  S2  모름→수동 포착: 카드→모르겠어요→일반 답변+안내 블록
      →"집주인이 반환을 거부했어요"→목적 포착→재분석(이전 답변 접힘)
  S4  자유 텍스트: 선택지 외 표현 → 3단계 매칭 → 편입 (D2 포함)
  S5  역할 변경: 임차인→"집주인 입장에서는?"→임대인 오버레이 재분석
      + L1·L2 히트 로그 확인(재검색 없음) + 시간 측정(≤ 전체 50%)
  S7  both 모드: 두 관점 섹션 병기 + 소제목 대칭 (D9) + 유형 불명 both 폴백(D11)
  S10 유형 불명 목적: "위험한 조항 점검해줘"(문서 없음)→common+업로드 안내
실행 환경: 운영 적용 후 운영 API 기준 (dev 결과는 참고용으로만 기록)
```

## C. S13 실제 Qwen 응답 경로 재검증 (sample → full)

```text
v5에서 검색 경로를 모델 응답 대체로 검증했다. 이번에는 실제 로컬 Qwen 응답으로:
  1) "퇴직금 받을 수 있나?" → 실제 Qwen 생성 답변에서
     easylaw 인용 + "생활법령 해설" 라벨 + 출처 링크 확인
  2) "법령상" 표현 문장이 law 소스 근거 없이 나오면 차단되는지 실제 응답으로 확인
  3) 정제기 JSON 준수율 실측: 실제 질문 20건 이상 → 준수율 95% 기준 측정
     (G2의 정제기 항목을 sample에서 full로 올리는 효과도 함께 얻는다)
  4) 응답 시간 실측 기록 (G2 참고 지표)
```

## D. 개체 사전 실제 말뭉치 측정 (sample → full)

```text
- 실제 운영 로그의 routing_decisions.purpose_text(익명화된 것)에서
  질문 표현 30건 이상 추출
- 동의어 확장 전/후 검색 적중률을 같은 질문 세트로 비교, 수치로 보고
- 확장 후 적중률이 확장 전보다 낮아지는 질문이 있으면 사례와 원인을 기록
```

## E. 자동 승인 판정 (D22·D23)

```text
1) G1~G4 전 항목의 coverage를 표로 정리:
     G1 시나리오 S1~S14 각각 / G2 정량 지표 각각 / G3 회귀 / G4 운영
2) 판정 규칙:
   - 전 항목 coverage=full AND 통과 → 자동 승인 기록
     (final_verification_report.md에 승인 시각·기준 리비전·지표 스냅샷 기록)
   - 하나라도 sample 또는 미실행 또는 미달 → "보류" + 미달 목록
3) 부분 승인 없음 (D22)
4) 승인 후에도 운영 모니터링(폴백률·되묻기·역할 변경 뷰)은 주간 리포트로 계속
```

## F. 산출물

```text
scripts/ops_apply_v12.sh        — 운영 적용 스크립트
scripts/verify_ops_v12.py       — 운영 적재 검증
scripts/smoke_ops_v12.py        — 운영 스모크
backups/pre_v12_easylaw_*.dump  — 운영 백업 (적용 직전 상태)
logs/ops/apply_*.log            — 적용 로그 (키 값 미포함)
scenario_results_full.md        — S1~S14 전체 실행 기록표 (B·C장 포함)
entity_dict_effect.md           — 개체 사전 실제 말뭉치 측정 결과 (D장)
final_verification_report.md    — G1~G4 coverage 표 + 자동 승인 판정 (E장)
```

## G. 금지 사항

```text
- 백업 없이 운영 upgrade 실행
- 운영 DB psql 직접 INSERT/UPDATE/DELETE (백업·복구 도구 제외)
- 키 값·접속정보를 로그·보고서에 기록
- 스모크 실패를 무시하고 적용 완료 처리
- sample 항목을 full로 표기 (측정 안 한 것은 미측정으로 기록)
- 부분 승인 (D22 위반)
```
