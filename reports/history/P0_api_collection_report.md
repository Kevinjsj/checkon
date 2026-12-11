# P0 생활법령 API 전용 전환 및 수집 진행 보고

기준: 2026-11-30, 개발 DB 5433. 운영 5432의 데이터·설정은 변경하지 않았습니다.

## 2026-11-30 수집 재개 결과

사용자가 할당량 확인 선행 조건을 해제한 뒤 기존 REST/JSON 수집기를 체크포인트에서 재개했습니다. 633건을 직렬 요청했고 288개 분야 중 286개를 완료했습니다. API 응답의 설명 누락·검증 실패는 고유 항목 2건(오류 기록 3행)입니다. 체크포인트 `data/legal_work/easylaw/eefb126f00c9490c9f4da98d6ae18213`에는 5,008개 고유 API 설명이 저장됐습니다. 기준 목록 4,978건보다 30건 많으므로 목록 시점 차이로 추정하며, 두 수치를 같은 모집단으로 단정하지 않습니다.

부분 응답은 전체 목록 비활성화를 하지 않는 방식으로 개발 DB에만 적재했습니다. 활성 API 문서는 1,259→5,008건(+3,749), 활성 청크는 2,559→9,777건(+7,218)입니다. 변경 문서 3,763건에는 기존 문서의 갱신도 포함됩니다. 새 소제목 용어 7,250개와 미확정 대분류 매핑 15개를 추가했습니다. `chunk_scope`와 `search_chunks`는 각각 1,433,340행으로 일치하며 PDF 검색 티어 3 미만은 0건입니다. 생활법령 coverage 안내에 API 전용과 현 수집 건수를 반영했습니다. 서비스 15000215의 SOAP 인증·할당량은 여전히 확인되지 않았으며, 이번 실행은 기존 REST/JSON 키를 사용했습니다.

신규 API 수집 후 PDF 의존 후보 6,585건을 정확한 문서 제목·소제목으로 다시 대조했으나 고유 일치 대체는 여전히 0건이었습니다. 해당 후보는 초안으로 유지합니다.

`scripts/issue_dev_verify_easylaw_import.py`로 체크포인트의 5,008개 항목과 개발 DB 활성 버전 키를 전수 대조했습니다. 누락·해시 불일치·예상 외 활성 API 문서는 각각 0건입니다.
설명 누락 두 분야를 체크포인트로 한 차례 재시도해 60회 요청했으나 동일한 3개 오류 기록이 재현됐습니다. 해당 항목은 임의 내용을 생성해 적재하지 않았습니다.

재현: `.venv\Scripts\python.exe -m paper_company.ingest.easylaw_fetch --resume data/legal_work/easylaw/eefb126f00c9490c9f4da98d6ae18213`; 이어서 `scripts/issue_dev_import_easylaw_resume.py`, `scripts/issue_dev_derive_easylaw_api.py`, `scripts/issue_dev_update_easylaw_coverage.py`, `scripts/issue_dev_p0_audit.py`를 실행했습니다. 적재 실행 ID는 `88e567c8-4d6d-4ec8-8d70-dccc0751ff4d`입니다.

## 최초 전환 시점(2026-11-27)에 확인된 것

- W10 D51에 따라 개발 DB의 `source_policy('easylaw','pdf')`를 `enabled_for_service=false`로 변경했습니다. 활성 PDF 청크 10,542건을 포함한 PDF 경로 `chunk_scope`의 `search_tier<3`은 0건입니다. PDF 원본·문서·구간·검색 청크를 삭제하지 않았습니다.
- PDF 생활법령 카탈로그 후보 6,585건은 초안으로 돌렸고, `pdf_dependent=true`인 공개 가능 카탈로그 항목은 0건입니다. 문서 제목과 구간 소제목의 **정확 일치**로만 API 대체를 시도한 결과, 고유 대체 0건·대체 없음 6,585건이었습니다. 유사도 연결은 하지 않았습니다.
- 기존 API 활성 문서 1,259건·활성 청크 2,559건은 유지됩니다. 전체 목표 4,978건 기준 미수집 약 3,719건이며 진행률은 약 25.3%입니다. `chunk_scope`와 `search_chunks`는 각각 1,426,083행으로 동일합니다.
- 기존 검색기의 생활법령 경로와 W5 후보 필터는 `collection_method='api'`만 허용하도록 고쳤습니다. 주간 워커의 API 한도 초과 시 PDF 재수집 폴백을 제거하고 기존 PDF 대량 다운로드 플래그의 코드·예시 설정을 제거했습니다.
- 공공데이터포털의 [서비스 15000215](https://www.data.go.kr/data/15000215/openapi.do)는 공식 안내상 **SOAP/XML**입니다. 현재 저장소의 `easylaw_fetch.py`는 별도 `open.easylaw.go.kr` REST/JSON 경로를 사용합니다. 따라서 기존 REST 키가 있다고 해서 15000215 활용 신청·인증·할당량이 확인된 것으로 볼 수 없습니다.

## 최초 전환 시점(2026-11-27)에 확인 불가였던 것

- 이 환경에서 서비스 15000215 전용 인증 정보의 설정을 찾지 못했습니다. 해당 활용 신청 상태와 일일 할당량도 확인할 수 없었습니다. 공식 공개 페이지에는 이 계정의 할당량이 표시되지 않습니다. **W10의 선행 조건에 따라 `--resume` API 수집을 시작하지 않았습니다.**
- 이번 단계에서는 신규 API 문서의 버전 키·본문 해시 검증, 증분 `chunk_scope`·용어집·대분류 매핑을 실행할 신규 문서가 없습니다. 개발 DB의 기존 API 문서·청크 증가분은 0입니다.
- `data/legal_raw`와 기존 PDF·API 원본은 이번 SQL·코드 변경의 대상이 아닙니다. 전후 파일 해시 전수 대조는 수행하지 않았으므로 해시 불변을 검증 완료로 표시하지 않습니다.

## 최초 전환 시점의 잔여 작업 기록

1. 서비스 15000215 활용 신청·유효 인증 방식·계정별 일일 할당량을 확인해 비밀값을 제외한 결과를 기록합니다. 기존 REST 수집기로 해당 서비스의 키와 할당량을 공유할 수 있는지도 별도 확인이 필요합니다.
2. 인증·할당량 확인 후 개발 DB 5433에서 기존 체크포인트를 사용해 직렬 `--resume`을 실행합니다. 오류 코드 `22` 또는 HTTP 429 발생 시 중단하고 다음 허용일에 재개합니다. 필요한 일수는 확인된 일일 할당량과 실제 문서당 요청 수로 계산해야 합니다.
3. 신규 API 문서마다 버전 키·본문 해시를 대조하고, 활성 API 문서·청크 증가분과 증분 파생 구조를 재검증합니다.
4. PDF 후보는 API 제목·소제목 고유 일치 대상이 생길 때만 새 근거에 연결하고 W3 전체 검증을 다시 거칩니다. 대체 불가 6,585건은 초안으로 유지합니다.

## 변경 제안

- 15000215 SOAP/XML과 기존 REST/JSON 수집기는 인터페이스가 다릅니다. 인증·할당량 확인 후 동일 문서 식별자·본문 표현을 제공하는지 표본 대조해야 하며, 다르면 SOAP 전용 어댑터를 별도 설계해야 합니다. 현재 두 서비스를 같은 할당량으로 간주하지 않습니다.

## 재현 쿼리·명령

- 정책·건수 감사: `.venv\Scripts\python.exe scripts/issue_dev_p0_audit.py` → `reports/P0_api_policy_audit.json`
- 정확 일치 대체 조사: `.venv\Scripts\python.exe scripts/issue_dev_p0_relink.py` → `reports/P0_pdf_api_relink.json`
- 개발 DB 데이터 리비전: `.venv\Scripts\python.exe scripts/issue_dev_alembic.py upgrade 20261127_w10_api_only_easylaw`
- 수집 재개 예정 명령: `.venv\Scripts\python.exe -m paper_company.ingest.easylaw_fetch --apply --resume data/legal_work/easylaw/eefb126f00c9490c9f4da98d6ae18213` (**선행 인증·할당량 확인 전 실행 금지**)

```sql
SELECT source_type,collection_method,enabled_for_service FROM source_policy
WHERE source_type='easylaw';
SELECT count(*) FROM chunk_scope WHERE source_type='easylaw'
  AND collection_method='pdf' AND search_tier<3;
SELECT count(*) FROM chunk_scope;
SELECT count(*) FROM search_chunks;
```
