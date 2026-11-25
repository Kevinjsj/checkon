# UI 브라우저 E2E 및 수동 체크리스트 검증 보고 (`ui_manual_checklist.md`)

```text
작성일: 2026-11-26
대상 서버: Next.js (127.0.0.1:3000), FastAPI (127.0.0.1:8000), Python Worker, PostgreSQL 16, Ollama qwen2.5:14b
검증 방식: Playwright Chromium headless E2E (web/e2e/analysis-flow.spec.ts)
실행 결과: 1 passed (6.2m), 실패 0건, 콘솔/페이지 오류 0건
증거 파일: artifacts/playwright_report.txt, artifacts/screenshots/*.png
```

---

## 1. 데스크톱 (`1280x800`) E2E 체크리스트 (3.5절 기준)

- [x] `/analyses/new`에서 약관 텍스트 입력 (`01-new-1280.png`)
- [x] 이용 목적 입력 (빈 목적 접수 → A단계 확인 대기 유도 후 `/review`에서 보완 입력)
- [x] 분석 접수 `202` 확인 및 `/analyses/[id]` 자동 전환
- [x] `/analyses/[id]/review`에서 A단계 확인 요청 표시 및 수정·확인 완료 클릭 (`02-review-1280.png`)
- [x] 확인 후 `queued` / `running` 전환 및 `/analyses/[id]/status` 실시간 진행 상태 표시 (`03-status-1280.png`)
- [x] 실제 `qwen2.5:14b` A~D 실행 완료 (`서버 작업 상태: completed`) 확인
- [x] `/analyses/[id]/results`에서 결과·근거·인용 검증 배지(`ambiguous` 차단 확인)·면책 고지 표시 (`04-results-1280.png`)
- [x] `/analyses` 분석 기록 목록 확인 및 UI 삭제 버튼 정상 동작 확인 (테스트 데이터 정리 완료)
- [x] `/cases` 검증된 사례 목록 화면 렌더링 확인

---

## 2. 모바일 (`375x812`) 반응형 레이아웃 체크리스트 (3.6절 기준)

- [x] `/analyses/new` (`375px`): 가로 스크롤 없음 (`scrollWidth <= innerWidth`), 입력 폼 한 열 배치 (`05-new-375.png`)
- [x] `/analyses/[id]/results` (`375px`): 가로 스크롤 없음 (`scrollWidth <= innerWidth`), 버튼 잘림 없음, 결과 카드 겹침 없음, 하단 고지 가림 없음 (`06-results-375.png`)

---

## 3. 첨부 스크린샷 목록 (`artifacts/screenshots/`)

1. [`01-new-1280.png`](file:///c:/projects/paper_company/artifacts/screenshots/01-new-1280.png)
2. [`02-review-1280.png`](file:///c:/projects/paper_company/artifacts/screenshots/02-review-1280.png)
3. [`03-status-1280.png`](file:///c:/projects/paper_company/artifacts/screenshots/03-status-1280.png)
4. [`04-results-1280.png`](file:///c:/projects/paper_company/artifacts/screenshots/04-results-1280.png)
5. [`05-new-375.png`](file:///c:/projects/paper_company/artifacts/screenshots/05-new-375.png)
6. [`06-results-375.png`](file:///c:/projects/paper_company/artifacts/screenshots/06-results-375.png)
