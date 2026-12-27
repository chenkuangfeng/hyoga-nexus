import { test, expect } from "@playwright/test";

/** 仅在 tests/test_screening.py 的 seed 数据与专用账号上运行。 */
test("条件选股、数据不足、加入分组与策略复用", async ({ page }) => {
  const url = process.env.GUANLAN_SCREEN_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立的选股测试库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/screening");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await expect(page.getByText("选股范围 · 全市场 A 股")).toBeVisible();
  await expect(page.getByLabel("自选分组")).toHaveCount(0);
  await button("执行筛选").click();
  await expect(page.getByText(/甲 SH.600001/)).toBeVisible();
  await page.getByRole("tab", { name: "数据不足 (2)" }).click();
  await expect(page.getByText("缺少市场最新日线")).toBeVisible();
  await page.getByRole("tab", { name: "命中 (1)", exact: true }).click();
  await page
    .getByRole("row", { name: /甲 SH.600001/ })
    .getByRole("checkbox")
    .check();
  await page.locator(".sc-page .ant-select").last().click();
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "命中" })
    .first()
    .click();
  await button("加入自选及分组 (1)").click();
  await expect(button("加入自选及分组 (0)")).toBeVisible();
  await button("保存策略").click();
  const title = "交叉" + Date.now();
  await page.getByLabel("策略名称").fill(title);
  await button("确认保存").click();
  await expect(
    page.getByText("编辑中 · " + title, { exact: false }),
  ).toBeVisible();
  await page.reload();
  await button("我的策略").click();
  await page
    .locator(".ant-drawer .sc-block")
    .filter({ hasText: title })
    .getByRole("button", { name: /运\s*行/ })
    .click();
  await expect(page.getByText(/甲 SH.600001/)).toBeVisible();
  const download = page.waitForEvent("download");
  await button("导出 CSV").click();
  expect((await download).suggestedFilename()).toContain("命中");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});
