import { expect, test } from "@playwright/test";

/** 使用无 Worker 的独立实例和至少一条沪深京证券名录，禁止派发实际采集。 */
test("全市场计划配置与本地选股", async ({ page }) => {
  const url = process.env.GUANLAN_UNIVERSE_E2E_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需全市场独立测试库");
  const submissions: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/schedules/universe/run"))
      submissions.push(req.url());
  });
  await page.route("**/api/v1/watchlist/refresh", (route) => route.abort());
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.locator(".ant-collapse-header").getByText("行情与技术指标",{exact:true}).click();
  const row = page.locator('tr[data-row-key="universe"]');
  await expect(row).toBeVisible();
  await expect(page.getByText("全市场日线覆盖")).toHaveCount(0);
  await row.getByRole("button", { name: /配\s*置/ }).click();
  await expect(page.getByLabel("全市场范围").first()).toBeAttached();
  await page.getByRole("button", { name: "保存配置" }).click();
  await expect(row.getByText("初始化 / 续采")).toBeEnabled();
  await page.locator(".ant-collapse-header").getByText("宏观与板块",{exact:true}).click();
  const boards = page.locator('tr[data-row-key="boards"]');
  await boards.getByRole("button", { name: /配\s*置/ }).click();
  const drawer = page.getByRole("dialog", { name: "配置计划任务 · boards" });
  await expect(drawer).toBeVisible();
  const toggle = drawer.getByRole("switch", { name: "全部目录成员" });
  if (
    !(await drawer
      .locator(".ant-select-selection-item")
      .filter({ hasText: "行业成员" })
      .count())
  ) {
    await drawer.getByLabel("采集数据集").first().click();
    await page
      .locator(".ant-select-item-option-content:visible")
      .filter({ hasText: /^行业成员/ })
      .first()
      .click();
    await page.keyboard.press("Escape");
  }
  if ((await toggle.getAttribute("aria-checked")) === "true")
    await toggle.click();
  await toggle.click();
  await expect(drawer.getByText(/行业成员 · 全部本地目录/)).toBeVisible();
  const saved = page.waitForResponse(
    (r) =>
      r.url().endsWith("/schedules/boards") && r.request().method() === "PATCH",
  );
  await drawer.getByRole("button", { name: "保存配置" }).click();
  expect((await (await saved).json()).collection.all_members).toBe(true);
  await page.goto(url + "/#/screening");
  await page.getByLabel("选股范围").first().click({ force: true });
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "全市场 A 股" })
    .click();
  await page.getByLabel("排除 ST").check();
  await page.getByLabel("排除停牌").check();
  await page.getByRole("button", { name: "执行筛选" }).click();
  await expect(page.getByText(/全市场 A 股内共 [1-9]/)).toBeVisible();
  expect(submissions).toEqual([]);
});
