import { test, expect } from "@playwright/test";
test("计划读取失败与刷新重试", async ({ page }) => {
  const url = process.env.GUANLAN_PLAN_UI_URL;
  test.skip(!url, "需本地前端地址");
  test.setTimeout(60000);
  let count = 0;
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/workspace"))
      return route.fulfill({
        json: {
          jobs: [],
          watchlist_markets: [],
          watchlist_symbols: [],
          audit: [],
          credentials: [],
        },
      });
    if (!path.endsWith("/plans")) return route.fulfill({ json: [] });
    count++;
    if (count === 1)
      return route.fulfill({
        status: 503,
        headers: { "X-Request-Id": "a".repeat(32) },
        json: { detail: "plan_records_missing" },
      });
    if (count === 3) return route.fulfill({ status: 502, body: "PRIVATE" });
    return route.fulfill({
      json: [
        {
          code: "base",
          name: "基础数据",
          datasets: [], configured: {}, batch: [], batch_only: [],
          active: [],
          enabled: false,
          managed: true,
          revision: 0,
          schedule_type: "daily",
          config: { time: "07:00" },
          summary: "每天 07:00",
        },
      ],
    });
  });
  await page.goto(url + "/#/jobs");
  await expect(
    page.getByText(/HTTP 503.*基础记录不完整.*请求编号/),
  ).toBeVisible({ timeout: 25000 });
  await page.getByRole("button", { name: /重\s*试/ }).click();
  const plan = page.locator('tr[data-row-key="base"]');
  await expect(plan).toBeVisible();
  await page.locator(".anticon-reload").last().click({ timeout: 5000 });
  await expect(page.getByText(/刷新失败，当前显示/)).toBeVisible();
  await expect(page.getByText(/HTTP 502/)).toBeVisible();
  await expect(page.getByText("PRIVATE")).toHaveCount(0);
  await expect(plan).toBeVisible();
});
