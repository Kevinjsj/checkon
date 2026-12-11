# W6 통합 상태

2026-11-27 운영 이식의 사전 확인·이식 순서·롤백 절차를 `docs/W6_migration_runbook.md`에 준비했습니다. 운영 5432 이식은 실행하지 않았습니다. 기존 원천 테이블의 기준선은 `id_baseline.json`으로 보존합니다.

W5의 순수 카드 엔진은 만들어졌지만 실제 assistant 턴은 `session_schema_state` UUID에, `issue_matches`는 `analyses.id` bigint에 연결돼 있습니다. 이 차이를 해결하는 저장 구조 변경과 기존 분석 워커·assistant API 연결이 필요합니다. 현재 카탈로그에 공개 가능한 자동 검증 항목이 없으며, 콘텐츠 시트에도 초안이 남아 있습니다. 따라서 `issue_discovery_enabled`는 꺼진 상태로 유지하고, 신규 카드를 기존 응답에 얹지 않았습니다.

사실 추출 실패·모델 시간 초과·인용 게이트 실패의 폴백, 세션 보존·삭제 확장, 스냅샷·교차 비교, 큐 우선순위와 지표는 통합 검증 전입니다. 플래그 off의 기존 응답 회귀 시험은 기존 테스트 스위트와 API 응답 검사로 이어서 확인해야 합니다.

`case_facts`, `issue_matches`, `issue_card_snapshots`, `crosscheck_results`는 스키마상 `analyses(id) ON DELETE CASCADE`로 연결돼 있고 `card_feedback`은 `issue_matches(id) ON DELETE CASCADE`를 따릅니다. 따라서 기존 분석 삭제의 최종 `db.delete(an)`이 실행되면 신규 행도 외래키로 함께 삭제됩니다. 실제 삭제·만료 데이터 대조는 아직 수행하지 않았습니다.

W5 순수 모듈 12개 검증은 통과했습니다. 기존 통합 assistant 테스트를 함께 실행한 결과 DB가 필요한 5개 시험은 샌드박스에서 127.0.0.1:5432 연결이 거부되어 실행되지 않았습니다. 운영 5432에 대한 쓰기나 테스트 DB 변경은 수행하지 않았습니다.

`paper_company.issue_discovery.cache_keys`에 입력 해시·추출기 버전 기반 사실 캐시 키와 사실 집합·역할·카탈로그 개정·엔진 버전·출처 정책 기반 매칭 캐시 키를 추가했습니다. 역할 전환은 매칭 키만 바꾸는 직접 점검 2건이 통과했습니다. 이는 키 생성 함수이며 실제 캐시 저장·무효화 경로에는 아직 연결되지 않았습니다. W5 순수 모듈과 함께 총 14개 테스트가 통과했습니다.
