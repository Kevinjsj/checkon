# Engine parameters

| 키 | 의미 | 제안값 |
|---|---|---|
| core_cards_max | 펼침 카드 상한 | 5 |
| folded_cards_max | 관련 규정 안내(접힘) 상한 | 5 |
| fact_chips_visible | 카드당 사실 칩 표시 수 | 8 |
| precedent_examples_max | 카드당 판례 예시 수 | 3 |
| quote_display_max_chars | 인용 표시 접기 기준 글자 수 | 500 |
| clarify_max_per_turn | 한 턴 되묻기 상한 | 3 |
| relevance_topk | 근거 검색 후보 상위 k | 10 |
| relevance_judge_max | 턴당 관련성 판정 호출 상한 | 5 |
| crosscheck_add_max | 교차 비교로 추가하는 후보 상한 | 3 |
| doc_term_facts_max | 문서 모드 term 사실 추출 상한 | 20 |
| extract_window_sentences | 사실 추출 1회 호출의 문장 수 | 40 |
| extract_consistency_enabled | 일관성 재추출 사용 | true |
| queue_summary_skip_depth | 이 길이 이상 대기 시 요약·교차 비교 생략 | 3 |
| verify_tuning_max_rounds | 검증기 튜닝 최대 회전 | 3 |
| law_rule_severity_map | 법령 조문 태그별 심각도 | penalty=3, deadline=2, remedy=2, duty=1 |
| catalog_wave_order | 카탈로그 구축 영역 순서 | labor, real_estate, consumer, finance, criminal, tax, admin, civil, family, other |
| response_time_target_sec | 응답 시간 목표 | null (2-5 측정 후 제안, 사용자 확인) |
| sensitive_retention_days | 민감 영역 보존 일수 | null (콘텐츠 확인 시트에서 사용자 확인) |
| audit_sample_size | 사후 감사 표본 크기 | null (첫 구축 결과 후 확정) |

플래그 목록: `issue_discovery_enabled`(기본 false), `deadline_calc_enabled`(기본 false), `crosscheck_enabled`(기본 true).
