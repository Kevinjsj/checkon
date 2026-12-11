# Gravity 최종 지시서 v7: 운영 기동·적용·전체 검증 → 자동 승인 도달

```text
작성일: 2026-11-26
기준: 통합 문서 v1.0, gravity-v5-implementation.md, v6 산출물
      (scenario_results_full.md, entity_dict_effect.md, final_verification_report.md)
목표: v6 최종 보고서의 미해결 항목을 전부 해소해
      G1~G4 전 항목 coverage=full + 통과 → 자동 승인(D23) 기록까지 완료한다.
전제: 시드·생활법령·개체 사전·회귀·원천 해시·정제기 실측(20/20)·Ollama 구조화 출력
      은 이미 완료. 이번 지시서는 "운영 기동 이후의 전부"를 다룬다.
```

## 0. v6 미해결 항목 정리 (이번 지시 범위)

```text
[환경] 운영 PostgreSQL(5432)·API(8000)·웹(3000) 미기동. Ollama(11434)만 응답.
       운영 DB는 PostgreSQL 16 — 명세(15+)와 호환되므로 그대로 사용한다.
[미실행] 운영 백업 → alembic upgrade head(20261128_v12_easylaw_runs)
         → 생활법령 운영 적재 → 서비스 기동 → 운영 스모크        → A장
[sample] S1~S14 운영 대상 재실행 + 브라우저 확인 항목                 → B장
[sample] 개체 사전 실제 말뭉치 측정 (사용자 말뭉치 수령 후)          → C장
[미실행] 유형 추정 정확도·역할 변경 시간·폴백률 등 운영 지표 수집    → D장
[보류]   패턴 튜닝 실측 — 운영 데이터 충분 후 별도 회전으로 분리      → D장(기록만)
[마무리] evaluate_v6_acceptance.py 재실행 → 자동 승인 기록           → E장
```

## A. 운영 기동·적용·스모크

### A-1. 사전 확인

```text
1) 운영 PostgreSQL 기동 확인 (pg_isready, 포트 5432)
2) alembic current 기록 (적용 전 상태 증명)
3) 디스크 여유 확인 (v6 기준 약 596GB — 충분)
4) 작업 시간대 확인: 서비스 재시작이 포함되므로 사용자와 시간을 맞춘다.
   사용자가 기동 시점을 지정하면 그 시간에 맞춰 실행한다.
```

### A-2. 운영 적용 (v6 스크립트 재사용)

```text
scripts/ops_apply_v12.sh 를 운영 환경에 맞게 실행한다. 순서:
  1) 적용 전 상태 기록 (alembic current)
  2) 운영 DB 백업: pg_dump -Fc → backups/pre_v12_easylaw_<stamp>.dump
  3) 백업 무결성: pg_restore --list 성공 확인
  4) alembic upgrade head → current == 20261128_v12_easylaw_runs 확인
  5) 생활법령 운영 적재:
     python -m paper_company.ingest.easylaw \
       data/legal_work/easylaw/442317ff606142bf9332bbf03ea2fa4a/export.repaired.json \
       --complete-domain lease --complete-domain employment --complete-domain loan --apply
  6) scripts/verify_ops_v12.py — 기대치 대조, 하나라도 다르면 중단
  7) API·워커·웹 기동 (같은 버전)
  8) scripts/smoke_ops_v12.py — 운영 스모크 3건
실패 시: 즉시 중단, 로그 보존, 롤백 절차(데이터 downgrade / pg_restore) 대기
```

### A-3. 운영 스모크 기대치

```text
S1  "도와줘" → common_info + both 폴백, fallback_level=3
S9  "퇴직금 받을 수 있나?" → 근로 도메인 스키마, 패턴 미실행, fallback_level=2,
    easylaw 인용 + "생활법령 해설" 라벨 + 출처 링크
S8  신규 유형 INSERT만으로 라우팅 (운영에 합성 유형 등록 후 제거 또는
    기존 유형으로 대체 — 방법을 보고서에 명시)
```

## B. S1~S14 운영 전량 재실행 (sample → full)

### B-1. 자동 수집

```text
python scripts/verify_v6_scenarios.py --json logs/ops/scenarios.json
→ 운영 API 기준으로 HTTP·캐시·답변 구조를 수집해 S1~S14 전체 기록
```

### B-2. 브라우저 확인 항목 (자동 수집으로 못 보는 것)

```text
- S2: 이전 답변 접힘 보존이 화면에서 실제로 동작
- S13: 출처 링크 클릭 동작, "생활법령 해설" 라벨 표시
- S7: both 답변의 소제목 대칭이 화면에서 유지
- S5: [관점 변경] UI 동작
확인 결과는 스크린샷 또는 체크리스트로 기록
```

### B-3. 운영 실모델 확인

```text
- S13: 운영 Qwen 응답에서 생활법령 근거 인용 + "법령상" 차단 게이트 동작 확인
  (v6의 유도 시험 결과를 운영 환경에서 재확인)
- S14: 실제 한국어 OCR(로컬 Tesseract kor 데이터)로 스캔 샘플 1건 이상 검증.
  OCR 샘플이 없으면 "미실행(샘플 없음)"으로 기록하고 통과로 간주하지 않는다.
```

## C. 개체 사전 실제 말뭉치 측정 (sample → full)

```text
- 사용자 제공 말뭉치(JSON 배열, 익명 질문 + expected 자료 ID)를 수령한다.
  형식: {"id":"q001","question":"...","expected":["easylaw:...","law:..."],"anonymized":true}
- 기준 완화(확정): "운영 질문 30건" → "실제 사용 기반 익명 질문 30건 이상"
  (운영 질문 로그가 아직 없으므로. 사유를 보고서에 기록)
- python scripts/measure_entity_v12.py <corpus.json> --json logs/ops/entity-dictionary.json
- 확장 전/후 적중률을 수치로 보고. 하락 사례가 있으면 원인 기록.
- 말뭉치가 준비되지 않으면 이 항목만 sample로 남기고, 나머지가 전부 full이면
  "조건부 승인 대기" 상태로 보고한다 (아래 E장 참고).
```

## D. 운영 지표 수집 시작 (미실행 → 수집 개시)

```text
- 운영 기동 후 지표 뷰 5개(폴백률·정제기 재요청·되묻기·역할 변경·패턴)가
  이벤트를 수집하는지 확인 (초기 이벤트 발생 후 조회)
- 유형 추정 정확도: 운영에서 실제 문서 분석 결과가 쌓이면 측정 가능.
  이번 회차에서는 "수집 개시 + 측정 방법 문서화"까지만 요구한다.
- 역할 변경 시간·폴백률: 동일 — 수집 개시 확인까지만.
- 패턴 튜닝 실측: 운영 데이터 충분 후 별도 회전으로 분리 (D17 정신 준용).
  이번 회차 판정에서 "미실행(운영 데이터 대기, 별도 과제로 분리)"으로 기록하고
  자동 승인 조건에서 제외한다 — 단, 승인 기록에 이 조건을 명시한다.
```

## E. 자동 승인 판정 (D22·D23)

```text
1) scripts/evaluate_v6_acceptance.py 재실행
2) 판정:
   a) G1~G4 전 항목 full AND 통과 → 자동 승인 기록 생성
      (승인 시각, 기준 리비전 20261128_v12_easylaw_runs, 지표 스냅샷 포함)
   b) 개체 사전 측정만 말뭉치 대기로 sample인 경우:
      → "승인 보류(말뭉치 대기)"로 기록. 나머지가 전부 full임을 명시.
      말뭉치 수령·측정 완료 후 재판정.
   c) 패턴 튜닝 실측은 D장에 따라 "별도 과제로 분리"되어 승인 조건에서 제외되나,
      승인 기록에 "패턴 튜닝 실측은 운영 데이터 충분 후 별도 회전" 조건을 남긴다.
3) 부분 승인 없음 (D22). 미달 목록이 하나라도 있으면 보류.
4) 승인 후 운영 모니터링은 주간 리포트로 계속한다.
```

## F. 산출물

```text
backups/pre_v12_easylaw_*.dump   — 운영 백업 (적용 직전)
logs/ops/apply_*.log             — 운영 적용 로그 (키·접속정보 미포함)
logs/ops/scenarios.json          — 운영 S1~S14 자동 수집 결과
scenario_results_full.md         — 운영 기준으로 갱신 (coverage full 표기)
logs/ops/entity-dictionary.json  — 개체 사전 측정 결과 (말뭉치 수령 시)
entity_dict_effect.md            — 측정 결과 갱신
final_verification_report.md     — G1~G4 최종 표 + 자동 승인 기록 또는 보류 사유
CHANGE_LEDGER.md                 — Ollama 구조화 출력 적용 등 엔진 개선 기록 추가
```

## G. 금지 사항

```text
- 백업 없이 운영 upgrade 실행
- 운영 DB psql 직접 INSERT/UPDATE/DELETE (백업·복구 도구 제외)
- 키 값·접속정보를 로그·보고서에 기록
- 질문 원문을 익명화 절차 없이 수집·저장 (세션·익명화 원칙 준수)
- 임시 DB 결과를 운영 통과로 표기
- 스모크 실패를 무시하고 적용 완료 처리
- sample 항목을 full로 표기, 부분 승인 (D22 위반)
- OCR 샘플 없이 S14를 통과 처리
```
