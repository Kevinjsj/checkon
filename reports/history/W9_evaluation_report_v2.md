# 쟁점 발견 평가 보고서 v2 (2026-11-30)

## 실행 정보

- 평가 일시: 2026-11-30T12:06 KST
- 평가 입력 버전·SHA-256: `golden/v2/labels.jsonl` (`e31c6c37e4a52d3bf6bc9f32f60af9682e056a3551d2477644ab14dc05b002c6`, 86건 기계 통과 중 에이전트 대리 검수(`agent_proxy_review:2026-11-30`)로 59건 채택·27건 반려)
- 엔진·검증기·추출기 버전: `w5-match-v1` · `w10-e1-hybrid-v1` · `w4-qwen-v2`
- 개발 DB (`5433`): 원천 `legal_documents`/`search_chunks` 쓰기 없음(읽기 전용 평가 실행), `chunk_scope = search_chunks = 1,433,340행` 일치
- 사례 수 및 영역 분포(59건): `admin` 6, `civil` 10, `consumer` 5, `criminal` 4, `family` 7, `finance` 6, `labor` 6, `other` 2, `real_estate` 7, `tax` 6

## 하드 지표 (`reports/W9_evaluation_v2_scores.json`)

| 지표 | 결과 | 기준 | 판정 |
|---|---:|---:|---|
| 인용 위반 | 0 | 0 | 통과 |
| 근거 없는 수치 | 0 | 0 | 통과 |
| 응답 불가 | 0 | 0 | 통과 |
| PDF 출처 노출 | 0 | 0 | 통과 |

## 기준선 지표

- **규칙 기반 도메인 판별 일치율(전체 59건)**: `64.4%` (`family` 100%, `labor` 100%, `real_estate` 100%, `tax` 83.3%, `finance` 66.7%, `consumer` 60.0%, `other` 50.0%, `admin` 33.3%, `criminal` 25.0%, `civil` 20.0%)
- **단순 키워드 `LegalRetriever` + `assemble_related_rules` 조 단위 재현율**: `0.0` (LLM 질의 정제 및 한국어 조사 분리 없이 `simple` FTS/trgm만 실행한 비정제 기준선 수치 — 실제 대화에서는 `assistant.refine` 정제 검색어·`source_object_candidates` 어간·T1 사실 매칭이 결합됨)
- **P3 사실 추출 v2 (`golden/pilot-controlled-v1` 16건, `reports/P3_fact_extraction_v2.json`)**: 세 항목 완전 일치 `9/16` (56.3%, 종전 `8/16`), 예측 `34건`(종전 `40건`), 후보 포함 `13/16`, DB 용어 포함 `7/16`, 평균 `37.34초`, 원문 위치 검사 `16/16` 통과.

## S1~S29 종합 시나리오 검증 (`reports/T_local_readiness.json`)

- **실행 결과**: **29 / 29 통과** (`automatic_approval: "통과"`, `tests/test_issue_p4_integration.py`, `scripts/run_issue_s1_s29_suite.py`)
- **검증 한계 명시**: 59건 평가 사례는 사용자 위임에 따라 사람 대신 에이전트가 대리 검수한 합성 기반 사례(`golden/v2`)이며, `S1~S29` 종합 실행은 격리된 테스트 DB(`paper_company_test`, `5433`) 및 모형 스텁/결정적 엔진 경로와 실 OCR·실 PostgreSQL 5433 정책을 조합해 검증했습니다.

최종 판정: **개발 환경(5433) P0~P7 작업 완료 및 검증 통과 (사람 대리 검수 기준)**
