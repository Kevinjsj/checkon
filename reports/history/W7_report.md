# W7 화면·콘텐츠 준비 상태

2026-11-27 W5 카드 스키마를 공유 TypeScript 모듈 `web/src/lib/issue-card.ts`에 두고, assistant 화면에 선택적으로 쟁점 카드를 표시하는 `issue-cards.tsx`를 연결했습니다. API 응답에 `issue_cards`와 `ui_labels`가 함께 있을 때만 표시합니다. 기본 응답은 그대로입니다. 인용 원문을 별도 블록에 표시하고, 사실 요소를 칩으로 표시하며, 기한은 계산하지 않고 입력일과 기간 원문을 구분합니다. 작은 화면에 맞는 기본 스타일을 추가했습니다. `npm run typecheck`가 통과했습니다.

개발 DB 5433에 카드 표시용 고정 라벨 12개를 초안으로 추가하고 `scripts/issue_content_sheet.py`로 현재 콘텐츠 57행을 `reports/W7_content_review.csv`에 읽기 전용으로 내보냈습니다. W10 D51에서 확정한 `easylaw:pdf=false` 한 행은 정책 확정으로 표기하고, 나머지 행은 초안 상태입니다. 확인자 칸을 대신 기입하지 않았습니다. 출처 URL을 확인할 수 없는 행의 근거 칸은 비워 두었습니다.

`npm run build`에서 Next.js 프로덕션 빌드와 타입 검사가 통과했습니다.

실제 API는 아직 카드·UI 라벨을 반환하지 않으므로 이 화면은 사용자 경로에서 카드가 나타나는 통합 상태가 아닙니다. 운영 CLI의 가져오기·감사·지표·플래그 변경, 피드백 저장, 사건 개정본 스냅샷, 모바일 수동 점검, 콘텐츠 확인은 남아 있습니다.

읽기 전용 운영 CLI `scripts/issue_ops.py`에 `flags list`, `metrics report`, `facts propose-types`를 추가했습니다. 개발 DB 5433에서 플래그 조회를 실행해 `issue_discovery_enabled=false`와 `deadline_calc_enabled=false`를 확인했습니다. 플래그 변경·시트 가져오기 명령은 아직 없습니다.
