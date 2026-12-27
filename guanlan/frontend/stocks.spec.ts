import { expect, test } from "@playwright/test";

/** 仅对关闭 Worker 且含 SH.600000 等至少 51 只样本的临时库执行。 */
test("股票信息按需打开详情、加入自选和配置快照", async ({ page }) => {
  const url = process.env.GUANLAN_STOCKS_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立股票信息样本库");
  test.setTimeout(80000);
  const details: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/analysis/stocks/")) details.push(r.url());
  });
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/stocks");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const table = page.locator(".gl-stock-directory");
  const first = table.locator('tr[data-row-key="SH.600000"]');
  await expect(first).toBeVisible({ timeout: 20000 });
  await table.locator(".ant-pagination-next").click();
  await expect(first).toHaveCount(0);
  await table.getByText("最新价", { exact: true }).first().click();
  await expect(first).toBeVisible();
  await page.getByLabel("股票搜索").fill("pfyh");
  await page.getByLabel("股票搜索").press("Enter");
  await expect(table.locator("tr[data-row-key]")).toHaveCount(1);
  expect(details).toHaveLength(0);
  await first.getByRole("checkbox").check();
  await table.getByText(/批量加入自选/).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("自选分组").first().click();
  await page
    .locator(".ant-select-item-option-content:visible")
    .filter({ hasText: "重点观察" })
    .first()
    .click();
  await page.keyboard.press("Escape");
  await modal.getByRole("button", { name: "加入自选" }).click();
  await expect(first.getByLabel("移出自选 SH.600000")).toBeVisible();
  const loaded = page.waitForResponse((r) =>
    r.url().includes("/analysis/stocks/SH.600000"),
  );
  await first.getByText("浦发银行").click();
  expect((await loaded).ok()).toBeTruthy();
  await page.getByRole("tab", { name: /股票信息/ }).click();
  await page.getByText("配置全市场快照").click();
  const row = page.locator('tr[data-row-key="quotes"]');
  await row.getByRole("button", { name: /配\s*置/ }).click();
  const drawer = page.getByRole("dialog", { name: "配置计划任务 · quotes" });
  await expect(drawer.getByLabel("全市场范围").first()).toBeAttached();
  await drawer.getByText("保存配置").click();
  await expect(row.getByText("立即执行")).toBeEnabled();
});
