import { expect, test } from "@playwright/test";

test("轻量市场情绪切换市场和日期", async ({ page }) => {
  const url = process.env.GUANLAN_SENTIMENT_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立测试库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/sentiment");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("连板天梯")).toBeVisible();
  await page.locator(".ant-select").filter({ hasText: "沪市" }).click();
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "港股" })
    .click();
  await expect(page.getByText(/港股不适用/)).toBeVisible();
  await expect(page.getByText("连板天梯")).toHaveCount(0);
  const read = page.waitForResponse((r) =>
    r.url().endsWith("sentiment/2024-01-02?market=HK"),
  );
  await page.getByLabel("统计日期").fill("2024-01-02");
  expect((await read).ok()).toBeTruthy();
  expect(errors).toEqual([]);
});
