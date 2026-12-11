# P2 — assistant 턴과 쟁점 저장 ID 경계 변경 제안

작성일: 2026-11-27  
상태: **사용자의 2026-11-30 자율 판단 위임에 따라 후보 A 채택. 개발 DB 스키마와 기능 플래그 경로 적용.**

## 확인된 것 — 현재 설계

W1의 `20261129_issue_m4_session.py`는 `case_facts.analysis_id`, `issue_matches.analysis_id`, `issue_card_snapshots.analysis_id`, `crosscheck_results.analysis_id`를 모두 `analyses.id`의 `bigint NOT NULL` 외래키로 정의합니다. `issue_card_snapshots.case_revision_id`도 `case_revisions.id`의 `bigint NOT NULL` 외래키입니다. `card_feedback.match_id`는 `issue_matches.id`를 참조합니다. W5 카드 스키마의 `card_id`는 저장된 `issue_matches.id`를 문자열로 직렬화하도록 설계됐습니다.

반면 `POST /api/v1/assistant/turns`는 `session_schema_state.session_id`(`uuid`)와 `turn_no`를 사용합니다. 현재 구현은 이 경로에서 `analyses` 행을 만들지 않습니다. 따라서 assistant의 질문·대화·문서 턴을 `case_facts`와 `issue_matches`에 직접 넣을 수 없고, 임시 카탈로그 ID를 카드 ID로 반환하면 영속 식별자 계약에 어긋납니다. 사건 개정본을 만들지 않은 턴은 `issue_card_snapshots`의 필수 `case_revision_id`도 채울 수 없습니다. 세션 만료 후 카드·피드백의 보존 범위 역시 결정해야 합니다.

## 변경 제안

### 후보 A — 세션·턴을 분석 ID로 매핑 (권장 초안)

`assistant_turn_analyses(session_id uuid, turn_no int, analysis_id bigint UNIQUE, created_at)`를 추가하고, 쟁점 발견을 수행하는 턴마다 내부 `analyses` 행을 하나 생성합니다. 새 행은 기존 워크스페이스에 속하되 일반 약관 분석과 구분하는 입력 종류를 기록합니다. `case_facts`·`issue_matches`·`crosscheck_results`는 기존 `analysis_id` 외래키를 그대로 사용합니다. 카드 ID는 `issue_matches` 삽입 후 생성된 `id`입니다. 사건 개정본을 실제로 만들 때에만 `issue_card_snapshots`를 생성하고, 그 전의 턴 결과는 별도 조회 가능한 매칭·근거로 유지하는 방안을 제안합니다.

- 장점: W1의 기존 ID 타입과 FK, W5 카드 ID 계약을 유지합니다. 기존 분석 삭제의 연쇄 삭제 규칙을 재사용할 수 있습니다.
- 단점: assistant 턴마다 내부 분석 행이 늘고, 일반 분석 목록·작업·권한·보존 정책에서 이 행을 구분해야 합니다. 세션 만료 때 매핑·분석·피드백을 함께 삭제하는 규칙이 필요합니다. 사건 개정본 없는 카드 재현은 별도 응답 저장 정책이 필요합니다.
- 마이그레이션 영향: 새 매핑 테이블과 인덱스, `analyses`의 입력 종류를 구분하는 최소 필드 또는 이미 존재하는 `input_data` 키, 세션 삭제 함수 확장. 기존 `issue_matches` 컬럼 변경은 필요하지 않습니다.
- 롤백: 기능 플래그를 끈 뒤 생성된 내부 분석과 매핑을 FK 역순으로 제거하고 새 테이블을 다운그레이드합니다. 기존 일반 분석 행은 건드리지 않습니다.

### 후보 B — 쟁점 테이블에 UUID 세션 소유권 추가

`case_facts`, `issue_matches`, `crosscheck_results`의 `analysis_id`를 nullable로 바꾸고 `session_id uuid` 및 `turn_no`를 추가해, 분석 ID와 세션 ID 중 정확히 하나가 있는 CHECK를 둡니다. assistant 결과는 세션 소유로 저장하고 `issue_matches.id`를 카드 ID로 반환합니다. `issue_card_snapshots`는 기존 사건 개정본 경로에 유지하되, 턴별 카드 보존이 필요하면 새 테이블 또는 nullable `case_revision_id`를 별도 설계합니다.

- 장점: assistant 경로를 일반 분석 행으로 포장하지 않고, 세션 만료 정책을 직접 적용할 수 있습니다.
- 단점: 네 테이블의 소유권·조회·삭제·캐시·FK 조건이 이원화됩니다. 현재 분석 ID 전제의 코드와 쿼리를 전수 수정해야 합니다. 세션 만료 후 카드 ID·피드백을 유지할지 즉시 지울지 결정이 필요합니다.
- 마이그레이션 영향: 기존 FK 컬럼 nullable 변경, UUID/턴 컬럼·CHECK·인덱스 추가, 만료 함수와 API 조회 수정. 기존 행은 `analysis_id` 경로로 보존됩니다.
- 롤백: 신규 세션 소유 행을 먼저 제거하고 UUID 컬럼·제약·인덱스를 제거한 다음 `analysis_id NOT NULL`을 복원합니다. 일반 분석 행의 FK를 대조해야 합니다.

### 후보 C — assistant 전용 쟁점 저장 계층

`assistant_case_facts`, `assistant_issue_matches`, `assistant_card_snapshots`를 세션·턴 UUID 키로 별도 둡니다. 이는 기존 테이블을 보존하지만 W5 카드 스키마의 `card_id = issue_matches.id` 계약을 바꾸거나 공통 식별자 계층을 추가해야 합니다. 저장·삭제 로직이 중복되므로 A·B보다 후순위입니다.

## 카드 ID·보존 결정 항목

어느 후보를 선택해도 응답 카드에는 DB 삽입 후의 안정적인 ID만 사용해야 합니다. 세션이 만료되면 기본적으로 카드·사실·피드백·교차 비교를 함께 삭제하고, 사용자가 사건 개정본으로 저장한 스냅샷만 해당 사건의 별도 보존 정책을 따르는 방안을 권장합니다. 세션 만료 후 카드 ID로 피드백을 제출하면 `404/expired`로 처리하고 다른 카드로 재사용하지 않습니다. 사건 개정본 스냅샷에는 발췌 원문을 넣지 않습니다.

## 영향받는 지시서와 코드

| 범위 | 변경 대상 |
| --- | --- |
| W1 | M4(`20261129_issue_m4_session.py`) 후속 리비전 또는 매핑 테이블 리비전, FK·보존 규칙 |
| W5 | `issue_discovery.engine`의 임시 카탈로그 ID를 저장된 매칭 ID로 치환하는 호출 계약, 스냅샷 생성 시점 |
| W6 | `api/assistant.py`, 분석 워커·결과 API, 삭제·만료 함수, 캐시와 피드백 조회 |
| W7 | 카드 ID를 사용하는 피드백 및 사건 이력 UI |

## 확인 불가·남은 작업

사용자가 2026-11-30에 P2 판단과 진행을 위임했습니다. 후보 A를 선택해 `assistant_turn_analyses`를 개발 DB 5433에 적용했습니다. `APP_ISSUE_DISCOVERY_ENABLED=true`인 턴은 내부 `analyses` 행을 만들고 `(session_id, turn_no)`에 매핑합니다. 일반 분석 목록에서는 이 내부 행을 숨깁니다. 개발 DB에서 매핑 ID 안정성과 분석 삭제 시 매핑·매치·피드백 연쇄 삭제를 롤백되는 트랜잭션으로 확인했습니다. 기능은 기본 꺼짐이며 운영 5432에는 적용하지 않았습니다. 카드 생성·재조회와 사건 개정본 경로는 별도 P4 검증이 필요합니다.

## 재현 경로

- 스키마: `migrations/versions/20261129_issue_m4_session.py`, `src/paper_company/models.py`의 `Analysis`, `CaseRevision`.
- 턴 생성: `src/paper_company/api/assistant.py`의 `create_turn()`.
- 카드 ID: `web/src/lib/issue-card.ts`, `src/paper_company/issue_discovery/engine.py`.
