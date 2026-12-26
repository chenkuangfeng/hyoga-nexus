import { test, expect } from "@playwright/test";

test("个人登录、清单和异步计划", async ({ page }) => {
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!password, "仅在已初始化的独立测试库运行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByText("新建清单").click();
  const name = "回归" + Date.now();
  await page.getByLabel("名称").fill(name);
  await page.getByPlaceholder(/SH.600519/).fill("SH.600519 HK.00700");
  await page.getByRole("button", { name: /保\s*存/ }).click();
  await expect(page.getByText(name)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByText("生成采集计划").click();
  await expect(page.getByText("已完成").first()).toBeVisible({
    timeout: 10000,
  });
  await page.locator(".ant-table-row-expand-icon").first().click();
  await expect(page.getByText(/HK.00700 ·/)).toBeVisible();
  await page.getByText("退出登录").click();
  await expect(page.getByLabel("工作台密码")).toBeVisible();
  expect(errors).toEqual([]);
});
