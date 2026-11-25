import { expect, test } from "@playwright/test";
import path from "node:path";

const SCREENSHOT_DIR = path.resolve(__dirname, "../../artifacts/screenshots");

test("분석 접수부터 확인·상태·결과·모바일 375px·목록 삭제까지 E2E 검증", async ({ page }) => {
  const consoleErrors: string[] = [];
  page.on("pageerror", (err) => consoleErrors.push(err.message));

  // 1. 1280px 데스크톱: /analyses/new 접속 및 입력
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/analyses/new");
  await expect(page.getByRole("heading", { name: /새 약관 분석/ })).toBeVisible();

  await page.fill("#analysis-title", "Playwright E2E 약관 검증");
  await page.fill(
    "#terms-text",
    "제10조(사업자 면책) 회사는 고의 또는 중대한 과실로 인한 손해를 포함하여 일체의 책임을 지지 않습니다.",
  );
  // 목적을 비워 A단계 waiting_user 확인 흐름을 실제로 검증
  await page.fill("#purpose-text", "");
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "01-new-1280.png"), fullPage: true });

  // 2. 접수 (202) 및 /analyses/{id} 리다이렉트 확인
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/analyses\/[0-9a-f-]{36}$/);
  const urlParts = page.url().split("/");
  const analysisId = urlParts[urlParts.length - 1];

  // 3. /analyses/[id]/review 이동 및 워커 waiting_user 대기 -> 확인 완료 클릭
  await page.goto(`/analyses/${analysisId}/review`);
  await expect(page.getByText("서버 작업 상태: waiting_user")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("사용자 확인이 필요합니다")).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "02-review-1280.png"), fullPage: true });

  await page.fill("#edit-purpose", "전자상거래 약관의 면책조항 및 설명의무 적법성 검토");
  await page.click('button:has-text("확인 완료 · 분석 실행/재개")');

  // 4. /analyses/[id]/status 이동 및 진행 상태 표시 확인 + 완료 대기
  await page.goto(`/analyses/${analysisId}/status`);
  await expect(page.getByText(/서버 작업 상태: (queued|running|completed)/)).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "03-status-1280.png"), fullPage: true });

  // 실제 Qwen2.5-14B A~D 완료 대기 (최대 8분)
  await expect(page.getByText("서버 작업 상태: completed")).toBeVisible({ timeout: 480_000 });

  // 5. /analyses/[id]/results 이동 및 결과·인용·면책 고지 확인 (1280px)
  await page.goto(`/analyses/${analysisId}/results`);
  await expect(page.getByRole("heading", { name: /분석 결과 및 검증된 법령·판례 근거/ })).toBeVisible();
  await expect(page.getByText(/법률 자문이나 적법성 보증이 아닙니다/)).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "04-results-1280.png"), fullPage: true });

  // 6. 375px 모바일 뷰포트 레이아웃 & 가로 스크롤 없음 검증
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/analyses/new");
  await expect(page.getByRole("heading", { name: /새 약관 분석/ })).toBeVisible();
  const newOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(newOverflow).toBe(false);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "05-new-375.png"), fullPage: true });

  await page.goto(`/analyses/${analysisId}/results`);
  await expect(page.getByRole("heading", { name: /분석 결과 및 검증된 법령·판례 근거/ })).toBeVisible();
  const resOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(resOverflow).toBe(false);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, "06-results-375.png"), fullPage: true });

  // 7. /cases 및 /analyses 목록 확인 + E2E 테스트 데이터 정리 삭제
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/cases");
  await expect(page.getByRole("heading", { name: /검증된 사례 목록/ })).toBeVisible();

  await page.goto("/analyses");
  await expect(page.getByRole("heading", { name: /분석 기록/ })).toBeVisible();
  await expect(page.getByText("Playwright E2E 약관 검증")).toBeVisible();

  page.on("dialog", (dialog) => dialog.accept());
  const rowCard = page.locator("div.card", { hasText: "Playwright E2E 약관 검증" }).first();
  await rowCard.getByRole("button", { name: "삭제" }).click();
  await expect(page.getByText("Playwright E2E 약관 검증")).toHaveCount(0);

  expect(consoleErrors).toEqual([]);
});
