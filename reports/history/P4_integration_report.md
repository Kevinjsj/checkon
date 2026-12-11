# P4 저장·API·UI·삭제 연결 완료 보고 — 2026-11-30

## 구현 및 통합 내역

- **P2 세션-분석 경계 + P4 오케스트레이션**: [service.py](file:///C:/projects/paper_company/src/paper_company/issue_discovery/service.py)에 `run_issue_discovery`, `issue_fallback_payload`를 구현하고 [assistant.py](file:///C:/projects/paper_company/src/paper_company/api/assistant.py)의 `POST /api/v1/assistant/turns`에 연결했습니다.
- **Fail-Closed 및 플래그 제어**: `APP_ISSUE_DISCOVERY_ENABLED` 또는 DB `feature_flags('issue_discovery_enabled')`가 켜져 있어도 검증 카탈로그(`issue_catalog`)가 없거나 모델 추출이 실패하면 빈 `issue_cards`와 `status="unavailable"`/`"degraded"`를 반환하며, 플래그 off 시 기존 응답 형식을 100% 유지합니다.
- **카드 생성·검증·영속화**: `assemble_catalog_cards`, `assemble_related_rules`, `validate_card`(V-A~V-K 재검증), `case_facts` 저장/역할 전환 재사용(`facts_reused`), `issue_matches`, `crosscheck_results`, `issue_card_snapshots` 발췌 제거(`snapshot_cards`), 긴급 배너(`emergency_cues`) 및 공식 상담 기관(`expert_resources`) 노출을 연결했습니다.
- **피드백 및 UI 정렬**: `POST /api/v1/assistant/feedback`(`card_feedback`)을 추가하고 [issue-card.ts](file:///C:/projects/paper_company/web/src/lib/issue-card.ts), [issue-cards.tsx](file:///C:/projects/paper_company/web/src/app/assistant/issue-cards.tsx), [page.tsx](file:///C:/projects/paper_company/web/src/app/assistant/page.tsx)의 `issue_cards`/`ui_labels`/`emergency_banner`/`expert_resources` 계약을 일치시켰습니다.
- **삭제·만료 연쇄 검증**: [test_issue_p4_integration.py](file:///C:/projects/paper_company/tests/test_issue_p4_integration.py) 3개 통합 테스트에서 플래그 on/off, A등급 카드 생성, 역할 변경 시 사실 재사용, 피드백 저장, `purge_expired_sessions()` 연쇄 삭제(`assistant_turn_analyses`, `case_facts`, `issue_matches`, `card_feedback`, `crosscheck_results`)를 모두 확인했습니다.
