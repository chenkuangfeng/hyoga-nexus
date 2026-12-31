import { test, expect } from "@playwright/test";

/** 使用 tests/test_selection.py 的 seed 和独立工作台账号。 */
test("日榜、个股量化与共享因子目录", async ({ page }) => {
  const url = process.env.GUANLAN_SELECTION_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立智能选股测试库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/selection");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("tab", { name: "策略设计" }).click();
  await page.getByRole("button", { name: "执行选股" }).click();
  const tab = (name: string) => page.getByRole("tab", { name, exact: true });
  await expect(tab("每日精选 2")).toBeVisible();
  await tab("候选池 30").click();
  await page.getByRole("button", { name: /样本 / }).first().click();
  await tab("个股量化").click();
  await page.getByRole("link", { name: "模型管理" }).click();
  await tab("因子实验室 · 925").click();
  await tab("模型管理").click();
  expect(errors).toEqual([]);
});
