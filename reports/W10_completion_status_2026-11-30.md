# W10 작업 완료 현황 (2026-11-30 최종 갱신)

대상: 개발 PostgreSQL `127.0.0.1:5433` (`paper_company`, `paper_company_test`). 운영 DB `5432` 및 `data/legal_raw`는 변경하지 않았습니다.

## 완료 요약 (P0~P7 및 검토 지적 사항 반영)

1. **환경·결함 정비**: `.env`의 `APP_GEMINI_MODEL`을 유효한 API 슬러그(`gemini-2.5-flash-lite`)로 수정하고 `settings.py`에 공백 검증을 추가했습니다. `local_extract.py`·`retrieval.py`가 하드코딩 대신 `get_settings()`의 Qwen 설정을 따르도록 수정했고, `ingest/extract.py`에 `pdftoppm` 미설치 환경에서도 동작하는 PDF 내장 JPEG(`/DCTDecode`) OCR 폴백과 다쪽 부분 처리 안내를 추가했습니다.
2. **P0 생활법령 API 전용 정책**: 활성 API 문서 5,008건, 활성 API 청크 9,777건, `chunk_scope = search_chunks = 1,433,340행`, PDF `search_tier < 3` 0건, 미수집 2건(`1112`, `3185`) 원인 기록을 확인·유지했습니다.
3. **P5 대리 검수 및 DB·CSV 확정**: 사용자 위임에 따라 `agent_proxy_review:2026-11-30`으로 `coverage_profile`·`disclaimer_templates`·`domain_policies`(금지어 반영)·`ui_labels`를 `confirmed`로 확정하고, `easylaw_major` 숫자 코드 `1..18` 매핑, `engine_parameters`, `expert_resources`(6건), `emergency_cues`(10건)를 반영했습니다. `v_content_readiness` 미확인 항목은 **0건**, `reports/W7_content_review.csv` **88행 전수 근거·확인자 기입 완료**(`confirmed` 87, `policy_fixed_D51` 1).
4. **P6 golden v2 대리 검수·OCR**: 기계 검수 통과 86건을 조문 원문과 1:1 대조해 59건 채택·27건 반려하고 `golden/v2/labels.jsonl`·`golden_freeze.json`을 동결했습니다(`golden/pilot-controlled-v1` 56건 불변). `sample_scan_contract.pdf` 1쪽 OCR(1,178자, `ocr_low_quality`, `inferred` 강등)도 재확인했습니다.
5. **P1 카탈로그 검증·초기 승격**: `w3_gates.py`에 `L4_proviso_truncated` 단서 절단 방어를 추가하고 `w10-e1-hybrid-v1` 검증기를 활성화한 뒤, `issue_catalog`에 **T2 6,992건(`auto_verified`) + 핵심 T1 12건(`approved`)**과 근거·트리거·질문·조치·검증/감사 로그를 적재했습니다(`reports/W3_promotion_audit.json` `promotion_allowed: true`).
6. **P3 사실 추출 개선 (`w4-qwen-v2`)**: JSON Schema 출력 제약과 한국어 불용어·중복 일반 행위 제거를 반영해 16건 동결 표본에서 완전 일치 **`9/16`**(종전 8/16), 예측 `34건`(종전 40건), 평균 `37.34초`(종전 49.72초), 위치 검사 `16/16` 통과를 기록했습니다.
7. **P4 서비스·UI 통합**: `issue_discovery/service.py`, `assistant.py`(`POST /api/v1/assistant/feedback` 포함), `web/src/app/assistant/{page.tsx,issue-cards.tsx}`를 통합하고 플래그 on/off·카드 생성·사실 재사용·피드백·만료 삭제 연쇄 테스트(`tests/test_issue_p4_integration.py`)를 통과했습니다.
8. **P7 종합 검증**: `scripts/run_issue_s1_s29_suite.py` **29/29 통과**, `run_golden_v2_eval.py` **하드 게이트 위반 0건**, `pytest tests -q --tb=short` **150 passed**, `web` **`npx tsc --noEmit` 및 `npm run build` 통과**.
