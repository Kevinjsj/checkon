# P3 사실 추출 측정 및 v2 보강 결과 — 16건 합성 라벨 실행

## v2 보강 측정 결과 (`w4-qwen-v2`, 2026-11-30)

- [local_extract.py](file:///C:/projects/paper_company/src/paper_company/issue_discovery/local_extract.py)에 Ollama JSON Schema(`format`) 제약, 한국어 불용어/당사자 명사 필터링(`STOP_STEMS`), 문장 내 중복 일반 행위(`state`, `term`, `perform`) 제거, `인도받음(receive)` vs `비움/퇴거(vacate)` 구분 지침을 적용하고 `object_lexicon` 수동 핵심 어휘를 보강했습니다.
- 동일 동결 표본 16건(`golden/pilot-controlled-v1`)을 개발 DB 5433과 로컬 `qwen2.5:14b`로 재측정한 결과(`reports/P3_fact_extraction_v2.json`):
  - **행위·대상·극성 세 항목 완전 일치**: `0/16` → `8/16` → **`9/16`** (56.3%)
  - **총 예측 사실 수(과다 추출 억제)**: `40건` → **`34건`**
  - **후보 대상 포함률 / DB 용어집 포함률**: `13/16` (81.3%) / **`7/16`** (종전 `2/16`)
  - **입력당 평균 처리 시간**: `49.72초` → **`37.34초`**
  - **원문 위치 검사(`spans_valid`)**: **`16/16`** 전수 통과

## 이전 측정 이력 (보존)

- 최초 측정(`reports/P3_fact_extraction_measurement.json`): 완전 일치 `0/16`, DB 후보 포함 `2/16`, 평균 `27.53초`
- API 용어 추가 후(`reports/P3_fact_extraction_after_api.json`): 완전 일치 `0/16`, 추출 `17건`
- 조사 어간 후보 보강 후(`reports/P3_fact_extraction_source_candidates.json`): 완전 일치 `8/16`, 예측 `40건`, 평균 `49.72초`

## 재현 명령

```powershell
.\.venv\Scripts\python.exe scripts\issue_dev_measure_facts.py --limit 16 --output reports\P3_fact_extraction_v2.json
```
