import { test, expect } from "@playwright/test";

/** 专用无 Worker 数据库，含三只自选、沪市名录和已配置的日线计划。 */
test("数据监控和日线核查", async ({ page }) => {
  test.setTimeout(90000);
  const url = process.env.GUANLAN_CENTER_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立数据中心样本库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/monitor");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await expect(page.getByText("全市场日线覆盖")).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "日线数据" })).toHaveCount(0);
  await expect(page.getByText("核心字段完整度")).toBeVisible();
  await page.getByRole("tab", { name: "数据集状态" }).click();
  await page.getByLabel("搜索数据集").fill("日线");
  await expect(page.locator('tr[data-row-key="日线"]')).toBeVisible();
  await expect(page.locator('tr[data-row-key="日线"]')).toContainText(
    "2026-01-08",
  );
  await page.getByRole("tab", { name: "个股完整度" }).click();
  await page
    .locator('tr[data-row-key="SH.600001"]')
    .getByRole("button", { name: /明\s*细/ })
    .click();
  await expect(
    page.getByText("2026-01-08", { exact: true }).last(),
  ).toBeVisible();
  await expect(page.getByText("逐日核对")).toBeVisible();
  await page.keyboard.press("Escape");
  await page
    .locator('tr[data-row-key="SH.600003"]')
    .getByRole("checkbox")
    .check();
  await page.getByRole("button", { name: /批量补采/ }).click();
  await expect(page.getByText(/SH.600003 · 2026-/).first()).toBeVisible();
  await button("提交补采").click();
  await expect(page.getByText(/已提交补采任务/)).toBeVisible();
  await page.getByRole("tab", { name: "监控概览" }).click();
  await page.getByRole("button", { name: /已检查股票/ }).click();
  await expect(page.locator('tr[data-row-key="SH.600004"]')).toBeVisible();
  expect(errors).toEqual([]);
});
