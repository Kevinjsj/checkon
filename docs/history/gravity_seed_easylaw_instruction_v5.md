# Gravity 개발 지시서 v5: 시드 원본 배치·적재 + 생활법령 수집·적재

```text
작성일: 2026-11-26
기준: 통합 문서 v1.0, integrated-v1.0-implementation.md
변경: seed_v1.1.sql·seed_v1.2_patch.sql 원본을 사용자가 프로젝트 폴더 루트에 배치했다.
      시드 전용 폴더가 없으므로, Gravity가 폴더를 만들어 옮기는 작업을 포함한다.
      지시서 v4의 "db/seeds/에 이미 있다"는 전제를 수정한다.
범위: (A) 시드 파일 배치 정리  (B) 시드 적재  (C) 재테스트
      (D) 생활법령 수집·DB 적재  (E) 개체 사전  (F) 검증·보고
```

## 0. 현재 상태와 확정 사항

```text
- 원본 시드 2종이 프로젝트 폴더 루트에 있다:
    ./seed_v1.1.sql
    ./seed_v1.2_patch.sql
- 원본은 유일한 시드 기준이다. 지시서 v3의 "재구성 시드" 결정은 폐기됨.
- 인증키는 환경파일의 easylaw_api 항목에 있다.
```

## A. 시드 파일 배치 정리

### A-1. 폴더 생성 및 이동

```text
1) 저장소 루트에 db/seeds/ 디렉터리를 생성한다.
   (저장소에 시드 디렉터리 관례가 이미 있으면 그 위치를 우선하고 사유를 기록)
2) 루트의 두 파일을 이동한다 (내용 수정 금지, 이동만):
     ./seed_v1.1.sql      → db/seeds/seed_v1.1.sql
     ./seed_v1.2_patch.sql → db/seeds/seed_v1.2_patch.sql
3) 이동 후 파일 해시(SHA-256)를 기록해 원본 동일성을 증명한다.
4) .gitignore 확인: 시드 SQL이 빌드 산출물 제외 규칙에 걸리지 않는지 확인하고,
   걸린다면 예외 규칙을 추가한다.
5) 최종 경로를 보고서에 기록한다.
```

## B. 시드 적재

### B-1. 적재 원칙

```text
- 데이터 리비전으로만 적재 (psql 직접 금지, P3·시드 절차 v1.0)
- 리비전 체인 (기존 위에 추가):
    20261128_v12_seed_data_v11  — db/seeds/seed_v1.1.sql의 INSERT 전체 실행
    20261128_v12_seed_data_v12  — db/seeds/seed_v1.2_patch.sql 전체 실행
  실행 방식(원본 파일을 읽어 실행 / 내용 포함) 중 택일하고 보고한다.
  어느 쪽이든 원본과의 동일성을 유지한다.
- patch는 반드시 v1.1 이후에 실행된다 (리비전 순서로 강제됨).
- patch의 DDL(ALTER TABLE ... ADD COLUMN IF NOT EXISTS)은 기존 구조 리비전과
  중복될 수 있다. 실제 스키마 덤프와 대조해 문제되면 patch의 DDL 부분만
  구조 리비전으로 흡수하고 데이터·뷰 부분은 데이터 리비전에 둔다. 근거를 보고.
- 기존 시작용 시드와 충돌: 원본은 ON CONFLICT DO NOTHING이므로 기존 값이 남는다.
  적재 후 기존 시작용 시드 행 중 원본과 다른 값은 목록으로 보고하고,
  원본 기준 정리가 필요하면 별도 데이터 리비전으로 처리한다(삭제 최소화).
- 롤백: downgrade(데이터) / 백업 복원(구조). TRUNCATE CASCADE 금지, stamp 금지
```

### B-2. 적재 순서

```text
1) dev: alembic upgrade head (신규 리비전 2개)
2) 검증 쿼리 (B-3)
3) 스모크 3건 (C-2)
4) 운영 백업 확보
5) 운영: alembic upgrade head → 검증 → 서비스 재시작 → 스모크 3건
```

### B-3. 검증 쿼리

```text
- 유형 4(contract + lease/employment/loan), 신호·목적·스키마·오버레이 건수
  → 원본 파일의 INSERT 건수와 대조 (기대치는 원본 기준 집계해 기록)
- patch 매핑 확인: deposit_return·lease_termination·restoration → contract.lease,
  severance·wage_hours·dismissal → contract.employment,
  interest_overdue·repayment·recovery → contract.loan,
  risk_review·common_info는 domain_type_id NULL
- question_reusable 기본 TRUE, question_mode_note 채워짐
- v_question_schema_resolver 조회 동작
- alembic current = 최신 head
```

## C. 재테스트 (시드 변경 후 전부 재실행)

```text
1) 전체 테스트 스위트 (기존 105개 + 신규) — 0 failed
2) 스모크 3건:
   S1  "도와줘" → common_info+both 폴백, fallback_level=3
   S9  "퇴직금 받을 수 있나?" → 근로 도메인 스키마, 패턴 미실행, fallback_level=2
   S8  신규 유형 INSERT만으로 라우팅 동작
3) 캐시 무효화: 시드 적재로 L2·L3 만료 키가 바뀌는지 로그 확인 (D10)
4) 시드 의존 시나리오 재실행: S2·S4·S5·S7·S10
5) 회귀: data/legal_raw 해시 변경 0건, 기존 약관 분석 동작 유지
```

## D. 생활법령 수집·DB 적재 (D18)

### D-1. 인증키

```text
- 환경파일의 easylaw_api 항목에서 키를 읽는다. 실제 이름·대소문자를 확인하고,
  다르면 실제 이름을 보고한다.
- 키 값은 코드·로그·보고서·테스트 출력에 기록 금지. 존재 여부만 확인한다.
- 첫 호출로 인증을 확인한다. 실패 시 원인(키 종류 불일치, 서비스 미신청 등)을 보고하고
  수집기 구현·단위 테스트까지만 진행한다(실수집은 키 해결 후).
```

### D-2. API 확인

```text
- 가이드: https://open.easylaw.go.kr/cso2/apiGuide/getApiGuideList.do
  (공공데이터포털 법제처_생활법령검색조회 서비스도 존재)
- 요청·응답 필드는 가이드 문서를 먼저 읽고 그 기준으로 구현한다. 필드 추측 금지.
- open.law.go.kr(법령·판례 API)와 별개 시스템이다.
```

### D-3. 수집기 구현

```text
- paper_company/ingest/easylaw_fetch.py 신규
- 수집 범위: 부동산/임대차, 근로/노동, 금융/금전거래 3개 분야
  → 분류 목록 조회로 해당 항목 선택 → 본문(관심규정해설) 조회
- 출력 형식(기존 적재기와 동일):
  { source_id, title, domain(lease|employment|loan), sections:[{heading, content}] }
- 요청 간 간격 두기, 재시도 3회 상한, 실패 항목은 건너뛰고 목록 기록
- 원본 응답은 별도 경로에 보관 (data/legal_raw 쓰기 금지, P12)
```

### D-4. DB 적재

```text
- search_chunks에 source_type='easylaw' (law·precedent와 구분)
- 청킹: 소제목(heading) 단위. 지나치게 길면 문단 경계로만 추가 분할
- 변경 감지: source_id + 본문 해시 → 변경분만 갱신, 사라진 항목은 비활성(물리 삭제 금지)
- ingest_run_id 부여, 실패 시 run 단위 롤백 (P14)
- 임베딩·FTS 생성은 기존 search_chunks 방식 그대로
- 갱신: 워커 주 1회 등록 + 최초 1회 수동 실행 명령 제공
  python -m paper_company.ingest.easylaw_fetch
```

### D-5. 표시·검증 규칙 (R3 정합)

```text
- 화면 라벨: "생활법령 해설" (법령 원문과 구분), 이용 약관에 따른 출처 표기 포함
- 1층 식별자 검증에서 조 번호 요구 제외, 2층 수치 검증은 동일 적용
- "법령상 ~다" 표현 문장은 source_type='law' 근거 필수 (easylaw만으로 불가)
- 질문 모드에서 easylaw 검색 비중 상승
```

## E. 개체 사전 (R7 연계)

```text
- legal_entities 초기 80~120건(임대차·근로·금전거래), 데이터 리비전 적재
  예: 보증금(전세보증금·임차보증금), 차임(월세·임대료), 퇴직금(퇴직급여),
      임금(월급·급여), 원금, 이자(이자율), 연체(지연손해금)
- 동의어 확장 전/후 검색 적중률을 같은 질문 세트로 비교, 수치로 보고
- 이후 확장은 운영 로그 기반 수동 리비전 (D20)
```

## F. 검증·보고

```text
테스트:
  - 수집기: 응답 파싱(고정 샘플)·재시도·키 미설정 처리 단위 테스트
  - 적재: 신규/변경/비활성/run 롤백 테스트
  - S13: 질문 모드 답변에서 easylaw 인용 + 라벨 구분 + "법령상" 문장 law 요구
  - 시드: B-3 검증 쿼리 + C 재테스트 전부
보고서 (기존 형식 + coverage 플래그):
  - 시드: 폴더 생성·파일 이동 결과와 해시, 리비전 2개 적재 방식,
          검증 쿼리 결과(기대 vs 실제), 기존 시작용 시드와의 차이 목록,
          patch DDL 처리 방식
  - 생활법령: 분야별 수집 건수, 실패 목록, 적재 chunk 수, 키 상태(값 제외),
              적재 후 질문 모드 답변에서 easylaw 인용 확인
  - 모든 항목에 coverage: sample|full, 미실행은 사유와 함께 "미실행"으로 기록
판정: 자동 승인(D23)은 G1~G4 전 항목 full+통과일 때만. 아니면 "보류".
```

## G. 금지 사항

```text
- 원본 시드 파일 내용 수정·삭제 (폴더 생성·이동만 허용)
- patch를 v1.1보다 먼저 실행
- 컬럼·API 필드 추측 구현
- 키 값 출력·기록
- psql 직접 적재, TRUNCATE CASCADE, stamp, data/legal_raw 쓰기
- 수집 실패를 숨기고 일부만 적재한 채 완료 처리
- 시드 변경 후 테스트를 재실행하지 않고 기존 결과로 통과 처리
```
