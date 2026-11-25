# 0~6단계 실제 개발 상태 점검 및 테스트 보고서 (`CHG-0011`)

```text
점검 기준: 개발 상태 점검 및 테스트 지시서 v1.0
점검 일시: 2026-11-25 22:16 ~ 22:34 KST
프로젝트: paper_company
종합 판정: PASS (모든 기대값 충족, 검토자 최종 판정 대기)
```

---

## 1. 사전 점검 중 발견·보완 사항 (실제 동작 확보)

실제 점검 과정 중 아래 4건의 계약 불일치를 발견하여 보완한 뒤 전체 검증을 재실행했습니다.
1. `src/paper_company/errors.py`: RFC 9457 오류 본문에 `request_id`와 함께 `trace_id` 필드 추가 (`6.3` 기대값 충족).
2. `src/paper_company/api/results.py`: `POST /api/v1/analyses/{analysis_id}/withdraw` 엔드포인트 구현 (`withdrawn_at` 기록 및 철회 상태 전환, `11.2` 충족).
3. `tests/fixtures/sample.txt`: 업로드 라이브 점검용 합성 약관 픽스처 추가 (`7.1` 충족).
4. `web/src/app/`: `13장` 점검 대상 라우트(`/analyses`, `/analyses/new`, `/analyses/[id]/review`, `/analyses/[id]/status`, `/analyses/[id]/results`) 추가 등록 및 프로덕션 빌드 확인.

---

## 2. 항목별 실제 실행 및 관측 결과

| 점검 영역 | 실제 관측 결과 | 판정 | 근거 산출물 |
|---|---|---:|---|
| **3. 환경 · Docker** | Python 3.12 / Node v24.22.1 / npm 11.19.1 / PostgreSQL 16.6 (`127.0.0.1:5432 - accepting connections`) / Ollama `qwen2.5:14b` (`14.8B Q4_K_M`) / Docker 컨테이너 0건 | **PASS** | [`verification_commands.txt`](file:///c:/projects/paper_company/artifacts/verification_commands.txt) |
| **4. DB 스키마 · 인덱스** | 26개 도메인 테이블 + `alembic_version` (총 27개). `ingest_run_id`, `version_id`, `segment_id`, `tsv`, `verification_status`, `snapshot`, `withdrawn_at` 모두 존재. `legal_fts_trgm`, `ix_search_chunks_tsv`, `ix_search_chunks_content_trgm`, `ix_legal_documents_ingest_run_id` 확인 | **PASS** | DB `information_schema` & `pg_indexes` |
| **5. 적재 수량 · HTML** | `legal_documents`: **130,986** (`law`: 5,632, `prec`: 125,354), `legal_versions`: **130,986**, `legal_segments`: **1,412,757**, `search_chunks`: **1,412,757**. Stage 2 리포트 및 `stage2_rejected_files.csv`: `invalid=50540`, `rejected=50540` (50,541줄) | **PASS** | [`stage2_ingest_report.json`](file:///c:/projects/paper_company/artifacts/stage2_ingest_report.json) |
| **6. API 계약 · 오류** | `/health/live` `ok`, `/health/ready` `ready: true`, `/api/v1/models` `default_provider: qwen` (`qwen2.5:14b`, `gemini.selectable: true`), `/analyses/not-a-uuid` HTTP 404 `application/problem+json` (`code`, `trace_id`, 스택 트레이스 없음) | **PASS** | 라이브 `curl.exe` 출력 |
| **7. 업로드 · 멱등 · 워커** | `POST /uploads` 202 + 동일 키 재요청 202 재사용 + 동일 키 다른 `.txt` 파일 **409 Conflict** (`idempotency_conflict`). `process_one` 실행 시 `queued → running → completed` (`extracted_chars=229`) 확인 후 `DELETE /analyses/{id}` 정리 완료 | **PASS** | 라이브 `curl.exe` + 워커 실행 |
| **8. 검색 · 색인 계획** | `tsv @@ plainto_tsquery('simple', '약관')`: **1,304건**, `content ILIKE '%약관%'`: **8,286건**. `EXPLAIN ANALYZE`: **`Bitmap Index Scan on ix_search_chunks_tsv` (`Execution Time: 0.353 ms`)** | **PASS** | PostgreSQL `EXPLAIN ANALYZE` |
| **9. Qwen · A~D** | `ollama show qwen2.5:14b` (`14.8B Q4_K_M`), 직접 추론 HTTP 200 한국어 응답(`안녕하세요! 어떻게 도와드릴까요?`), `scripts/test_qwen14b.py` 통과, 실제 Qwen A~D 스모크(12회 호출, 4건 인용 전수 `verified`) | **PASS** | [`stage3_qwen_smoke_report.md`](file:///c:/projects/paper_company/artifacts/stage3_qwen_smoke_report.md) |
| **10~12. 확인·게시·사례** | `waiting_user → confirm → queued → completed`, `cancel → retry`, 미검증/모호 인용 게시 차단(`422`), `D approve` 단독 게시 차단, `already_finalized` 불변(`409`), `withdraw` (`withdrawn_at` 기록), 사례 append-only 리비전·재사용 전부 테스트 통과 | **PASS** | [`verification_test_results.txt`](file:///c:/projects/paper_company/artifacts/verification_test_results.txt) |
| **13. Next.js 빌드** | `tsc --noEmit` 0 오류 + `next build` 성공. `/analyses`, `/analyses/new`, `/analyses/[id]/review`, `/analyses/[id]/status`, `/analyses/[id]/results` 및 `/`, `/history`, `/cases` 전체 8/8 라우트 빌드 완료 | **PASS** | [`nextjs_build.log`](file:///c:/projects/paper_company/artifacts/nextjs_build.log) |
| **14. 보안 · 바인딩** | 포트 8000 `127.0.0.1` 전용 Listen(`0.0.0.0` 없음), `paper` `rolsuper: false`, `pg_hba.conf` `scram-sha-256` 전용(trust 없음), `.env` `.gitignore` 포함, `alembic.ini` 및 작업공간 전체 구/현 비밀번호 노출 0건 (단, `.git` 미초기화 환경으로 파일 스캔 병행) | **PASS** | [`security_check.txt`](file:///c:/projects/paper_company/artifacts/security_check.txt) |
| **15. 원본 무결성** | `raw_hash_before.csv` (`364,875`개) vs `raw_hash_after.csv` (`364,875`개) 대칭 차집합 **0건 (`HASH_DIFF_COUNT=0`)** | **PASS** | [`raw_hash_before.csv`](file:///c:/projects/paper_company/artifacts/raw_hash_before.csv), [`raw_hash_after.csv`](file:///c:/projects/paper_company/artifacts/raw_hash_after.csv) |
| **16. 전체 테스트** | `.\.venv\Scripts\pytest.exe -v` 실행 결과 **68 passed, 0 failed, 0 skipped (2.98s)** | **PASS** | [`verification_test_results.txt`](file:///c:/projects/paper_company/artifacts/verification_test_results.txt) |

---

## 3. 백그라운드 프로세스 상태

점검 중 기동한 PostgreSQL 및 FastAPI(Uvicorn) 서버는 점검 완료 직후 모두 안전하게 종료하였으며, 현재 실행 중인 백그라운드 작업은 **0건**입니다.
