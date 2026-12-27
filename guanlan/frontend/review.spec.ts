import { test, expect } from "@playwright/test";

/** 仅在含 SH.600001、测试甲/乙同榜记录的专用隔离库执行。 */
test("盘后复盘、披露下钻、选股、保存判断与揭晓", async ({ page }) => {
  test.setTimeout(65000);
  const url = process.env.GUANLAN_REVIEW_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要复盘测试样本");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/reviews");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "生成复盘" }).click();
  await expect(page.getByText("十项复盘")).toBeVisible();
  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出当前版" }).click();
  expect((await downloading).suggestedFilename()).toMatch(/^复盘-\d+\.json$/);
  const tab = async (name: string) =>
    page.getByRole("tab", { name, exact: true }).click();
  await tab("情绪");
  await expect(page.getByText("历史分位与周期")).toBeVisible();
  await tab("热点");
  await expect(
    page.getByRole("cell", { name: "人工样本", exact: true }).first(),
  ).toBeVisible();
  await tab("席位");
  await expect(
    page.getByRole("cell", { name: "测试甲", exact: true }).first(),
  ).toBeVisible();
  await expect(page.getByLabel(/席位共现关系/)).toBeVisible();
  await tab("联合研究");
  await page.getByPlaceholder("席位代码", { exact: true }).fill("A");
  await page.getByPlaceholder(/先写下当时判断/).fill("隔离测试样本");
  const saved = page.waitForResponse(
    (r) => r.url().endsWith("/cases") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: /冻结判断与样本/ }).click();
  expect((await saved).ok()).toBeTruthy();
  await page.getByRole("button", { name: "揭晓表现" }).first().click();
  await expect(
    page.getByRole("columnheader", { name: "事件收益", exact: true }),
  ).toBeVisible();
  await tab("历史回放");
  await expect(page.getByText("冻结版本", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});
