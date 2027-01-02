import { expect, test } from "@playwright/test";

/** 使用无 Worker 的独立实例和至少一条沪深京证券名录，禁止派发实际采集。 */
test("全市场计划配置与本地选股", async ({ page }) => {
  const url = process.env.GUANLAN_UNIVERSE_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需全市场独立测试库");
  const submissions: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/plans/close/run")) submissions.push(req.url());
  });
  await page.route("**/api/v1/watchlist/refresh", (route) => route.abort());
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const row = page.locator('tr[data-row-key="close"]');
  await row.getByRole("button", { name: /配\s*置/ }).click();
  await page.locator('.ant-select[aria-label="日线范围"]').click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: /^全市场$/ })
    .click();
  await expect(page.getByLabel("全市场范围").first()).toBeAttached();
  await page.getByRole("button", { name: "保存配置" }).click();
  await expect(row.getByText("立即执行")).toBeEnabled();
  await page
    .locator('tr[data-row-key="base"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  const drawer = page.getByRole("dialog", { name: /基础数据/ });
  await drawer.getByRole("checkbox", { name: "行业成员", exact: true }).check();
  await drawer.getByRole("checkbox", { name: "行业成员全部目录成员" }).check();
  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/plans/base") && r.request().method() === "PUT",
  );
  await drawer.getByRole("button", { name: "保存配置" }).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  expect(response.request().postDataJSON().datasets["同花顺行业成员"].all_boards).toContain("同花顺行业成员");
  await page.goto(url + "/#/screening");
  await page.getByLabel("选股范围").first().click({ force: true });
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "全市场 A 股" })
    .click();
  await page.getByLabel("排除 ST").check();
  await page.getByLabel("排除停牌").check();
  await page.getByRole("button", { name: "执行筛选" }).click();
  await expect(page.getByText(/全市场 A 股内共 [1-9]/)).toBeVisible();
  expect(submissions).toEqual([]);
});
