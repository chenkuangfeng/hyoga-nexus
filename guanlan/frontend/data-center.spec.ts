import { test, expect } from "@playwright/test";

/** 专用无 Worker 数据库，含三只自选、沪市名录和已配置的日线计划。 */
test("策略管理、监控和日线核查", async ({ page }) => {
  const url = process.env.GUANLAN_CENTER_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立数据中心样本库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/strategies");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await button("新建策略").click();
  await button("保存策略").click();
  const title = "核查" + Date.now();
  await page.getByLabel("策略名称").fill(title);
  await button("确认保存").click();
  await expect(
    page.getByText("编辑中 · " + title, { exact: false }),
  ).toBeVisible();
  await page.goto(url + "/#/strategies");
  const block = page.locator(".sc-block").filter({ hasText: title });
  await block.getByRole("button", { name: /运\s*行/ }).click();
  await expect(page.getByText(/甲 SH.600001/)).toBeVisible();
  await page.goto(url + "/#/monitor");
  await expect(page.getByText("全市场日线覆盖")).toBeVisible();
  await page.getByLabel("搜索数据集").fill("日线");
  await expect(page.locator('tr[data-row-key="日线"]')).toBeVisible();
  await expect(page.locator('tr[data-row-key="日线"]')).toContainText("2026-01-08");
  await button("检查日线缺口").click();
  await page
    .locator('tr[data-row-key="SH.600001"]')
    .getByRole("button", { name: /明\s*细/ })
    .click();
  await expect(
    page.getByText("2026-01-08", { exact: true }).last(),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page
    .locator('tr[data-row-key="SH.600003"]')
    .getByRole("checkbox")
    .check();
  await page.getByRole("button", { name: /批量补采/ }).click();
  await expect(page.getByText("SH.600003 · 2026-01-07")).toBeVisible();
  await button("提交补采").click();
  await expect(page.getByText(/已提交补采任务/)).toBeVisible();
  await page.getByText("全市场 A 股", { exact: true }).last().click();
  await expect(page.locator('tr[data-row-key="SH.600004"]')).toBeVisible();
  expect(errors).toEqual([]);
});
