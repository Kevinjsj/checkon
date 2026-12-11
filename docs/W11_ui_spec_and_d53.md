# W11 UI 보완 및 D53 화면용 생활영역 반영 명세 (2026-11-30)

## 1. D53 화면용 생활영역 6개 및 기타 경로

| 코드 | 화면 이름 | 부제 | 진입 유형 | 내부 영역 대응 |
| --- | --- | --- | --- | --- |
| `home_housing` | 집·임대차 | 전세·월세·계약 갱신·보증금·수리·퇴거 | `question` | `real_estate` |
| `home_work` | 일·근로 | 고용·해고·임금·퇴직금·근로계약 | `question` | `labor` |
| `home_money` | 돈·거래 | 빌려주기·빌리기·보증·채권추심·할부 | `question` | `finance` |
| `home_consumer` | 물건·소비 | 온라인 구매·중고거래·구독·환불·AS | `question` | `consumer` |
| `home_family` | 가족·상속 | 혼인·이혼·상속·양육 | `question` | `family` |
| `home_document` | 계약서·약관 | 문서 입력 — 어떤 계약이든 여기로 | `document` | 문서 입력 포커스 |
| `(기타)` | 기타 질문 | 위에 안 맞는 모든 것 (`other` 및 미분류) | 단일 입력창 기본 경로 | `other`, `civil`, `criminal`, `tax`, `admin` |

## 2. 데이터베이스 및 시드 반영 ([20261130_w11_d53_ui_domains.py](file:///C:/projects/paper_company/migrations/versions/20261130_w11_d53_ui_domains.py))

- `ui_life_domains`: 6개 화면 생활영역·내부 영역 매핑·카탈로그 웨이브 준비 여부(`wave_ready`)·승인 상태 저장
- `ui_situation_examples`: 입력창 하단 상황 예시 칩 11건 저장(모두 [W7_content_review.csv](file:///C:/projects/paper_company/reports/W7_content_review.csv)에 포함해 `agent_proxy_review:2026-11-30`으로 대리 검수 확정)
- `engine_parameters`: `domain_confirm_threshold = 0.65` 추가
- `ui_labels`: W11 문구 9종(`service_promise_short`, `service_promise_detail`, `understood_panel_title`, `domain_confirm_prompt`, `basis_toggle_open`, `basis_toggle_close`, `empty_perspective_notice`, `explanation_aid_title`, `readonly_snapshot_notice`) 추가

## 3. 3단계 자동 영역 판별 및 UI 구성 ([service.py](file:///C:/projects/paper_company/src/paper_company/issue_discovery/service.py), [page.tsx](file:///C:/projects/paper_company/web/src/app/assistant/page.tsx))

1. **3단계 영역 판별 (`infer_domain_3stage`)**: ① 입력 신호(문서 유형·키워드) → ② 사실 기반(`case_facts` × `object_lexicon.domain_codes`) → ③ 카탈로그 매칭(`issue_cards`) 순서로 판별하고, 확신도가 `domain_confirm_threshold` 미만일 때만 비차단 영역 확인 프롬프트를 반환합니다.
2. **UI 구조 반영**:
   - 서비스 약속 고지: 첫 화면 한 줄 + 접힌 상세
   - 단일 입력창 아래 상황 예시 칩 배치(클릭 시 입력란 채움)
   - 이해한 내용 패널 + 되묻기 하이브리드(부족 필드 1~2개는 패널 내 통합, 3개는 별도 구역)
   - 요약 우선 카드 + 2단계 근거 펼치기 (`issue-cards.tsx`)
   - 관점 `both` 두 구역 분리 및 빈 관점 한 줄 접기, 결과 하단 설명 보조 구역, 이전 턴 읽기 전용 렌더

## 4. 스냅샷 스키마 변경 제안 (W5 v1.0 → v1.1)

- `issue_card_snapshots.cards` 및 `understood` 당시 값(역할·영역·확신도) 영속 스키마 확장은 W5 카드 스키마 v1.0 변경 사항이므로 별도 스키마 개정(`schema_version: "1.1"`)으로 관리하도록 분리 기록하며, 현행 스냅샷 v1.0 계약과의 호환성을 유지합니다.
