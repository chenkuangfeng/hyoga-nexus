import { test, expect } from "@playwright/test";

/** 使用无 Worker 的龙虎榜演示库，只预览计划，不保存或派发任务。 */
test("分组管理、动态范围预览与两项研究计划", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  test.setTimeout(60000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("龙虎榜模型评估", { exact: true })).toBeVisible();
  await expect(page.getByText("龙虎榜每日研究", { exact: true })).toBeVisible();
  await page
    .locator(".ant-collapse-header")
    .getByText("行情与技术指标", { exact: true })
    .click();
  await expect(page.locator('tr[data-row-key="universe"]')).toBeVisible();
  await page
    .locator('tr[data-row-key="prices"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  await expect(page.getByLabel("采集数据集").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await page
    .locator(".ant-collapse-header")
    .getByText("基本面与事件", { exact: true })
    .click();
  await page
    .locator('tr[data-row-key="events"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  await page.locator('.ant-select[aria-label="采集数据集"]').click();
  await page
    .locator(".ant-select-item-option:not(.ant-select-item-option-disabled)")
    .first()
    .click();
  await page.keyboard.press("Escape");
  await page.locator('.ant-select[aria-label$="范围"]').first().click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "自选＋龙虎榜" })
    .click();
  await page.getByText("预览采集范围").click();
  await expect(page.getByText(/水位覆盖/)).toBeVisible();
  expect(errors).toEqual([]);
});
