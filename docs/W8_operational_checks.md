# W8 운영 증거 수집 및 스캔 입력 준비

## S11 만료 배치

개발 환경에서 워커를 기동하면 시작 직후, 이후 86,400초 간격으로 `purge_expired_sessions()`를 호출합니다. 함수가 존재할 때 호출하고 트랜잭션 커밋 뒤 `session_retention_purge` 로그에 삭제 세션 수를 기록합니다. 로그 수집기의 시각과 `deleted_sessions`를 함께 보존합니다. 실행 전후 아래 읽기 전용 쿼리의 건수와 익명화 상태를 저장합니다. 이 절차는 운영 DB에 직접 실행하기 전에 격리 환경에서 검증합니다.

```sql
SELECT count(*) AS eligible FROM session_schema_state
WHERE last_active_at <= now() - make_interval(days => coalesce(
  (SELECT retain_days FROM retention_policies WHERE target_table='session_schema_state'),30));
SELECT count(*) AS anonymized FROM schema_history WHERE anonymized AND session_id IS NULL
  AND evidence IS NULL AND old_value IS NULL AND new_value IS NULL;
SELECT count(*) AS detached FROM clarify_events WHERE session_id IS NULL AND session_hash IS NOT NULL;
```

현재 함수는 `schema_history`의 `session_id`, `evidence`, `old_value`, `new_value`를 비우고 `session_hash`를 기록합니다. `clarify_events`의 `session_id`를 비우고 해시를 기록합니다. `pipeline_metrics_events`도 설정된 보존기간 이후 세션 ID를 해시로 대체합니다. 신규 분석 테이블 4종의 보존·삭제 경로는 W6 통합 점검 대상입니다.

## S12 인용 게이트

`.venv\Scripts\python.exe scripts/verify_issue_s12_gate.py`를 실행해 `artifacts/s12_gate.json`에 합성 입력별 기대·실제 결과를 보존합니다. `all_blocked`는 모든 후보 문장이 거부되면 `fallback_required=true`로 표시합니다. 실제 서비스의 일반 안내 전환은 T의 통합 실행에서 별도 확인합니다. 쟁점 카드의 인용 게이트는 현재 별도 `card_gate` 구현이며 공통 모듈 재사용은 미완입니다.

## S14 로컬 OCR

현재 경로 탐색에서 `pdftoppm`은 확인됐고 `tesseract`는 확인되지 않았습니다. 로컬 Tesseract 실행 파일과 `kor.traineddata`, `eng.traineddata`를 설치하고 실행 파일 디렉터리를 PATH에 추가한 뒤 `tesseract --list-langs`로 두 언어를 확인합니다. OCR은 외부 서비스로 보내지 않습니다. 스캔 PDF는 Poppler로 페이지를 PNG로 렌더링하고, PNG·JPEG와 함께 로컬 Tesseract의 `kor+eng`로 처리합니다. 반환 상태는 `partial / ocr_low_quality`입니다.

스캔 시험 자료는 PDF·PNG·JPEG 중 하나, 1~3페이지, 가급적 300dpi 이상, 기울어짐이 적고 글자가 선명한 이미지를 사용합니다. 이름·주민번호·연락처·계좌번호·서명은 제출 전 가립니다. OCR 추출 텍스트는 원본과 대조하고, 낮은 품질의 문서 조항은 확정된 직접 인용으로 취급하지 않습니다. W4 `extract_facts(..., quality='low')`는 사실 확실성을 최대 `inferred`로 제한합니다.

## 생활법령 PDF 반복 줄

`.venv\Scripts\python.exe scripts/issue_dev_repeat_report.py`는 개발 DB 5433만 읽고 `reports/W8_repeat_inventory.json`을 생성합니다. 문서별로 공백을 정규화한 20~400자 줄이 `pdf_attribution_repeat_min`회 이상 서로 다른 청크에서 반복되는지 집계합니다. `출처`, `찾기 쉬운 생활법령`, `이 책자는`, `본 자료는`으로 시작하는 반복 줄을 안내문 후보로 분류합니다. 해시와 청크 ID만 보고하며 원문·PDF는 삭제하지 않습니다.

반복 줄이 본문 청크 안에 섞였으면 청크 전체를 `search_tier=3`으로 올리지 않습니다. 기존 W2 규칙은 청크 **전체가** 출처 안내 문구로 시작하고 같은 본문이 반복된 경우만 제외 후보로 표시합니다. 줄 단위 후보는 청킹 경계나 인용 손실을 검토한 뒤 후속 구조화 규칙에 반영해야 합니다. 출처 표시는 문서 메타에서 유지합니다.
