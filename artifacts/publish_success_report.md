# 합성 판례 기반 게시 성공 테스트 보고서 (`publish_success_report.md`)

```text
작성일: 2026-11-25
대상 DB: paper_company_test
모델: qwen2.5:14b (실제 Ollama 호출)
소요 시간: 284.55초
결과: PASS
```

---

## 1. 합성 판례 시드 데이터 (4.2절 기준)

- **사건번호**: `2026가합0001` (`SYNTH_PREC_2026가합0001`)
- **법원 / 선고일**: `테스트법원` / `2026-01-01`
- **판시사항 (`holding`)**: `약관 조항의 설명의무`
- **판결요지 (`summary`)**: `사업자는 중요한 약관 조항을 명확히 설명해야 한다.`
- **이유 (`reasoning`)**: `설명 없이 고객에게 불리한 조항을 적용할 수 없다.`

## 2. 실행 로그 요약

```text
[1] 합성 판례 적재 및 분석 생성 완료: analysis_id=56035e07-9a21-4907-bfc6-8a3067cc554e
[2] A~D 완료: run_status=completed, findings=3, citations=5, verified_citations=5
[3] D verdicts=['approved', 'needs_revision', 'needs_revision'], publish_eligible=[True, False, False]
[4] POST /finalize status=200, body={"analysis_id":"56035e07-9a21-4907-bfc6-8a3067cc554e","analysis_finalization_id":"87f02b30-1a53-425d-8cf5-ca7a9d83629f","status":"published","published_findings_count":1,"excluded_findings_count":2,"finalized_at":"2026-11-26T00:08:28.302536+09:00","disclaimer":"본 분석 결과는 입력된 약관과 검색된 법령·판례 근거를 구조화한 참고 자료이며, 법률 자문이나 적법성 보증이 아닙니다."}
[5] 중복 POST /finalize status=409, body={"type":"urn:paper-company:problem:already_finalized","title":"Conflict","status":409,"detail":"이미 게시 확정된 실행입니다. 게시 후 수정은 새 버전 실행으로만 가능합니다.","code":"already_finalized","instance":"/api/v1/analyses/56035e07-9a21-4907-bfc6-8a3067cc554e/finalize","request_id":"c865404b11fa4f4cb8706b9a5154d9ef","trace_id":"c865404b11fa4f4cb8706b9a5154d9ef"}
[6] GET /results 검증 완료: result_status=published, finalization_id=87f02b30-1a53-425d-8cf5-ca7a9d83629f, published_findings=1
[7] DB analysis_finalizations count=1
[PASS] 합성 판례 기반 게시 성공 전체 흐름 검증 완료 (284.55s)
```
