import { expect, test } from "@playwright/test";

/** 配合 test_dragon.seed 的隔离库快照，验证发布版和历史回放。 */
test("龙虎榜研究与相似案例", async ({ page }) => {
  test.setTimeout(80000);
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/dragon");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByText("龙虎榜原始报告", { exact: true }).click();
  await expect(page.getByText("样本题材", { exact: true })).toBeVisible();
  await page.locator(".ant-table-row-expand-icon").first().click();
  await expect(
    page.getByRole("columnheader", { name: "相似日期", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/#\/picks$/);
  await page.goto(url + "/#/quant/backtests");
  await page.getByText("历史样本回放", { exact: true }).click();
  await expect(page.getByText("历史版本验证")).toBeVisible();
  await page.goto(url + "/#/quant/factors");
  await page.getByText("分析记录", { exact: true }).click();
  await page.getByText("历史样本分析", { exact: true }).click();
  await expect(page.getByText("候选因子", { exact: true })).toBeVisible();
  await page.getByPlaceholder("编号或名称").fill("C19");
  await expect(
    page.getByRole("cell", { name: "买额历史分位", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("tabpanel", { name: "因子库", exact: true })
    .getByRole("button", { name: "展开行" })
    .first()
    .click();
  await expect(page.getByText("五分组净收益 · 从低到高")).toBeVisible();
  await page.getByRole("tab", { name: "历史覆盖", exact: true }).click();
  await expect(page.getByText(/披露覆盖 ·/)).toBeVisible();
  await page.getByRole("tab", { name: "训练与消融" }).click();
  const finished = page.waitForResponse(
    (r) =>
      r.url().includes("dragon/experiments") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "运行滚动训练" }).click();
  expect((await finished).ok()).toBeTruthy();
  await expect(page.getByText(/有效训练或测试数据不足/)).toBeVisible();
  await page.getByPlaceholder("选择日期回放").click();
  await page.locator(".ant-picker-cell-in-view").first().click();
  await expect(page.getByText(/回放 · 含后续修订/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("游资资料单入口与席位看板", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  await page.goto(url + "/#/overview");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page
    .locator(".ant-menu-submenu-title")
    .getByText("游资分析", { exact: true })
    .click();
  const menu = page.locator(".ant-menu");
  for (const name of ["龙虎榜总览", "游资看板"])
    await expect(menu.getByRole("link", { name })).toHaveCount(0);
  await menu.getByRole("link", { name: "游资资料" }).first().click();
  await page.getByPlaceholder("搜索网名、营业部或席位代码").fill("样本A");
  const row = page.locator('tr[data-row-key="A"]');
  await expect(row).toContainText("15 个样本");
  await row.click();
  const panel = page.getByRole("dialog");
  await expect(panel.getByText("净买后表现", { exact: true })).toBeVisible();
  await expect(panel.getByText("T+10", { exact: true })).toBeVisible();
  await expect(panel.getByText("最近参与记录", { exact: true })).toBeVisible();
  await panel.getByText(/网名与标注依据/).click();
  await panel.getByLabel("研究别名").fill("示例网名");
  await panel.getByLabel("依据", { exact: true }).fill("隔离测试");
  await panel.getByRole("button", { name: "保存标注" }).click();
  await expect(row).toContainText("示例网名");
  await panel
    .getByRole("button", { name: "SH.600001", exact: true })
    .first()
    .click();
  await expect(page.getByText("规则综合分", {exact:false})).toBeVisible();
  await page.getByRole("tab",{name:"游资龙虎榜"}).click();
  const detail = page.locator(".stock-evidence");
  await expect(detail.getByText(/买入席位 · 原始披露/)).toBeVisible();
  await expect(detail.getByText(/卖出席位 · 原始披露/)).toBeVisible();
  await expect(detail.getByText("最大席位买入占比")).toBeVisible();
  await expect(detail.getByText(/无法判断是否离场/)).toBeVisible();
  for (const name of ["行情技术","资金流向","量化分析","财务估值","市场情绪","综合评分","AI投研","资讯公告","决策总览"]) {
    await page.locator(".stock-study").getByRole("tab",{name,exact:true}).click();
    await expect(page.locator(".stock-study").getByRole("tab",{name,exact:true})).toHaveAttribute("aria-selected","true");
  }
  await page.getByText("返回游资看板").click();
  await expect(panel).toBeVisible();
});

/** 只改写隔离样例的最新一日，核对减仓提示和历史日期切换。 */
test("游资资料后续净卖不推断清仓", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  await page.route("**/overview?section=profiles&*", async (route) => {
    const response = await route.fetch(),
      json = await response.json();
    const row = json.seats.find(
      (r: { code: string; day: string }) =>
        r.code === "A" && r.day === json.day,
    );
    Object.assign(row, { buy: 5000, sell: 15000, net: -10000 });
    await route.fulfill({ response, json });
  });
  await page.goto(url + "/#/hot-money/profiles");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.locator('tr[data-row-key="A"]').click();
  await page.getByText("后续净卖", { exact: true }).click();
  await expect(page.getByText("规则综合分", {exact:false})).toBeVisible();
  await page.getByRole("tab",{name:"游资龙虎榜"}).click();
  const detail = page.locator(".stock-evidence");
  await expect(detail.getByText(/存在减仓迹象/)).toBeVisible();
  await expect(detail.getByText(/无法确认清仓/)).toBeVisible();
  await expect(detail.getByText("50.0%", { exact: true })).toBeVisible();
});
