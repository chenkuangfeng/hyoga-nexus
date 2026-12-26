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

test("真实清单行情、增量同步与明细", async ({ page }) => {
  test.skip(
    !process.env.GUANLAN_LIVE_E2E || !process.env.GUANLAN_E2E_PASSWORD,
    "只在专门准备的四地测试清单执行",
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(process.env.GUANLAN_E2E_PASSWORD!);
  await page.keyboard.press("Enter");
  await page.getByText("清单行情", { exact: true }).click();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  const resp = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/daily-sync"),
  );
  await page.getByText("同步日线", { exact: true }).click();
  const id = (await (await resp).json()).id;
  await expect(
    page
      .getByRole("row")
      .filter({
        has: page.getByRole("cell", { name: String(id), exact: true }),
      })
      .first(),
  ).toContainText("已完成", { timeout: 35000 });
  await page.getByText("清单行情", { exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("row")
    .filter({ hasText: "腾讯控股" })
    .getByText("查看日线")
    .click();
  await expect(page.getByText(/最近 90 条收盘价/)).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});
