# 3단계 실제 Qwen2.5-14B A~D 스모크 및 색인 검증 보고서

```text
작성일: 2026-11-25
작성자: 그래비티
대상 모델: qwen2.5:14b (Qwen2.5-14B-Instruct Q4, Ollama 127.0.0.1:11434)
워크플로우: LangGraph StateGraph (A → B → C → 인용 검증 → D)
```

---

## 1. 실제 `qwen2.5:14b` 종단간 스모크 실행 결과

합성 법령 1건(`약관의 규제에 관한 법률 제7조`)을 `paper_company_test` DB에 적재하고 실제 Ollama `qwen2.5:14b` 모델로 `run_analysis_pipeline`을 실행한 실측 결과입니다. (실행 후 테스트 DB 정리 완료)

- **총 소요 시간**: 273.72초
- **최종 실행 상태**: `completed` (`current_step = "done"`, `model_name = "qwen2.5:14b"`)
- **총 모델 호출 수**: 12회 (전수 `completed`, 실패 0건, Gemini 자동 폴백 없음)
  - `stage_a_understand`: 1회 (13.3초, input 224 / output 74 tokens)
  - `stage_b_plan`: 1회 (28.4초, input 244 / output 291 tokens)
  - `stage_c_analyze`: 8회 (1차 4쟁점 + D 재조사 루프 2차 4쟁점)
  - `stage_d_review`: 2회 (1차 재조사 요청 → `B → C → 인용 검증 → D` 재순환 동작 확인)
- **코드 기반 인용 검증 결과**:
  - 생성된 `Finding`: 4건
  - 검증된 `Citation`: 4건 전수 `verification_status = "verified"` (`quote_start`, `quote_end`, `quote_hash` 정확 매칭)
  - 게시 판정: 합성 코퍼스에 판례 데이터가 없어 D가 `needs_revision`을 유지함에 따라 `publish_eligible = false`로 안전 차단 확인

---

## 2. `search_chunks.tsv` GIN 색인 적용 후 실측 (`paper_company` 1,412,757건)

`20261125_stage3_v2_schema` 마이그레이션으로 `search_chunks.tsv` (`GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED`) 및 `ix_search_chunks_tsv` GIN 색인을 구축한 후 전체 건수 집계(`COUNT(*)`) 실측 결과:

| 키워드 | 매칭 건수 | 응답 시간 |
|---|---:|---:|
| `소비자` | 650건 | 157.2 ms |
| `법률` | 83,297건 | 358.3 ms |
