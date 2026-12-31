import { test, expect } from "@playwright/test";

/** 只面向独立测试库。确认新版导航、真实手动任务、占位和回退地址。 */
test("工作台、研究导航与批量评分", async ({ page }) => {
  test.setTimeout(120000);
  const url = process.env.GUANLAN_WORKBENCH_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立工作台测试库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", (r) => {
    if (r.status() >= 500) errors.push(r.url());
  });
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url!);
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("市场参与动向", { exact: true })).toBeVisible({
    timeout: 20000,
  });
  const menu = async (name: string) =>
    page
      .getByRole("link", { name, exact: true })
      .first()
      .click({ timeout: 6000 });
  const group = async (name: string) =>
    page
      .locator(".ant-menu-submenu-title")
      .getByText(name, { exact: true })
      .first()
      .click();
  await group("工作台");
  await menu("我的自选");
  await page.getByRole("button", { name: "综合评分", exact: true }).click();
  await expect(page.getByText("AI 评分 · 待接入")).toBeVisible();
  await page.getByRole("button", { name: /计算 1 只/ }).click();
  await expect(
    page.getByRole("dialog").getByText("SH.600001", { exact: true }),
  ).toBeVisible({ timeout: 25000 });
  await page.keyboard.press("Escape");
  await menu("智能选股");
  await expect(page.getByText("AI 分析 · 待接入")).toBeVisible();
  await page.getByRole("button", { name: "保存并应用配置" }).click();
  await page.locator(".ant-popconfirm .ant-btn-primary").click();
  await page.getByRole("button", { name: "运行已保存版本" }).click();
  await expect(page.getByText(/最终入选/)).toBeVisible({ timeout: 30000 });
  await group("量化研究");
  await menu("因子中心");
  await page.getByRole("button", { name: "收藏", exact: true }).first().click();
  await page.getByText("只看收藏", { exact: true }).click();
  await menu("回测中心");
  await menu("因子中心");
  await page.getByText("分析记录", { exact: true }).click();
  await page.getByRole("button", { name: "新建实验" }).click();
  await expect(page.getByText("联合检验", { exact: false })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByText("历史样本分析", { exact: true }).click();
  await expect(page.getByText("选择已发布报告")).toBeVisible();
  await page.keyboard.press("Escape");
  await group("游资分析");
  await menu("龙虎榜总览");
  await expect(
    page.getByText("个股资金博弈", { exact: true }).first(),
  ).toBeVisible();
  await menu("游资看板");
  await expect(page.getByText("最近参与记录", { exact: true })).toBeVisible();
  await menu("每日精选");
  await page.getByText("历史推荐", { exact: true }).click();
  await expect(page.getByText("普通量化 T+5 胜率")).toBeVisible();
  await group("采集管理");
  await menu("任务中心");
  await expect(page.getByText(/工作台任务 · 最近/)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(url + "/#/overview");
  await expect(page.getByText("市场参与动向", { exact: true })).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});
