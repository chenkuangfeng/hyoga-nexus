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
  await expect(page.locator("tbody tr[data-row-key]")).toHaveCount(8);
  await page
    .locator('tr[data-row-key="close"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  const daily = page.getByRole("checkbox", { name: "日线", exact: true });
  await expect(daily).toHaveCount(1);
  await expect(daily).toBeChecked();
  await expect(page.getByLabel("执行时间")).toHaveValue("16:00");
  const all = page.getByRole("checkbox", { name: "全选可用项" });
  await all.check();
  await expect(page.getByLabel("全市场范围")).toHaveCount(0);
  await page.keyboard.press("Escape");
  // 演示库其他计划保留 CSV 导入记录，宏观计划为空白草稿。
  await page
    .locator('tr[data-row-key="other"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  await expect(page.getByLabel("执行时间")).toHaveValue("21:00");
  await expect(all).toBeChecked();
  await expect(page.getByLabel("自动定时调度")).not.toBeChecked();
  await all.uncheck();
  await expect(page.getByText("已选 0 项")).toBeVisible();
  await all.check();
  await expect(page.getByRole("button", { name: "保存配置" })).toBeEnabled();
  await page.keyboard.press("Escape");
  await page
    .locator('tr[data-row-key="finance"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  const dialog = page.getByRole("dialog", { name: /财务与公司事件/ });
  const item = dialog.getByRole("checkbox", { name: "事件索引", exact: true });
  if (!(await item.isChecked())) await item.check();
  await dialog.locator('.ant-select[aria-label="事件索引范围"]').click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "自选＋龙虎榜" })
    .click();
  await page.getByText("预览采集范围").click();
  await expect(page.getByText(/事件索引.*水位覆盖/).first()).toBeVisible();
  await page.keyboard.press("Escape");
  await page
    .locator('tr[data-row-key="evaluation"]')
    .getByText("查看研究")
    .click();
  await expect(page).toHaveURL(/#\/hot-money\/lab$/);
  await page.getByRole("link", { name: "任务中心" }).click();
  await page.locator('.ant-select[aria-label="按计划任务筛选日志"]').click();
  const options = page.locator(".ant-select-item-option");
  await expect(options).toHaveCount(9);
  await expect(options.filter({ hasText: "龙虎榜每日研究" })).toHaveCount(1);
  const response = page.waitForResponse((r) =>
    r.url().endsWith("/plans/close/logs"),
  );
  await options.filter({ hasText: "收盘行情" }).click();
  expect((await response).ok()).toBeTruthy();
  expect(errors).toEqual([]);
});

/** 清除演示库在页面上的旧 CSV 选择，仅拦截保存请求验证首次配置。 */
test("基础数据按目录采集或指定名称，指数显示中文并提交代码", async ({
  page,
}) => {
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  test.setTimeout(60000);
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.route("**/api/v1/workspace", async (route) => {
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({ response });
    const json = await response.json();
    for (const task of json.schedules) task.collection = null;
    await route.fulfill({ json });
  });
  await page.route("**/api/v1/plans/base", (r) =>
    r.fulfill({ json: { ok: true } }),
  );
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page
    .locator('tr[data-row-key="base"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  const drawer = page.getByRole("dialog", { name: /基础数据/ });
  const all = drawer.getByRole("checkbox", { name: "全部目录成员" });
  await expect(all).toBeChecked();
  await expect(
    drawer.getByRole("checkbox", { name: "板块目录" }),
  ).toBeChecked();
  await expect(
    drawer.getByRole("combobox", { name: "industry对象" }),
  ).toHaveCount(0);
  await expect(drawer.getByText(/沪深300 · 000300/).first()).toBeVisible();
  await all.uncheck();
  await expect(
    drawer.getByRole("combobox", { name: "industry对象" }),
  ).toBeVisible();
  await expect(
    drawer.getByRole("combobox", { name: "concept对象" }),
  ).toBeVisible();
  await all.check();
  await drawer.locator('.ant-select[aria-label="指数选择"]').click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "中证1000" })
    .click();
  await page.keyboard.press("Escape");
  const req = page.waitForRequest(
    (r) => r.url().endsWith("/plans/base") && r.method() === "PUT",
  );
  await drawer.getByRole("button", { name: "保存配置" }).click();
  const parts = (await req).postDataJSON().parts;
  expect(parts.boards.targets.index).toContain("000852");
  expect(parts.boards.all_members).toBe(true);
  expect(parts.reference.datasets).toContain("板块目录");
});

test("六个计划的指标逐项唯一，全市场与个股只提交一种范围", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  test.setTimeout(120000);
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.route("**/api/v1/workspace", async (route) => {
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({ response });
    const json = await response.json();
    for (const t of json.schedules) t.collection = null;
    await route.fulfill({ json });
  });
  await page.route("**/api/v1/plans/*", (r) =>
    r.fulfill({ json: { ok: true } }),
  );
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const seen = new Set<string>();
  for (const code of ["base", "live", "close", "capital", "finance", "other"]) {
    await page
      .locator('tr[data-row-key="' + code + '"]')
      .getByRole("button", { name: /配\s*置/ })
      .click();
    const drawer = page.getByRole("dialog");
    await expect(
      drawer.getByRole("checkbox", { name: "全选可用项" }),
    ).toBeChecked();
    const names = await drawer
      .locator("tbody tr[data-row-key] input[type=checkbox]")
      .evaluateAll((list) => list.map((el) => el.getAttribute("aria-label")!));
    expect(names.length).toBeGreaterThan(0);
    for (const name of names) {
      expect(seen.has(name), name).toBe(false);
      seen.add(name);
    }
    if (code === "live" || code === "close") {
      const name = code === "live" ? "行情快照" : "日线";
      expect(names).toContain(name);
      await drawer
        .locator('.ant-select[aria-label="' + name + '范围"]')
        .click();
      await page
        .locator(".ant-select-item-option:visible")
        .filter({ hasText: /^全市场$/ })
        .click();
      await expect(
        drawer.locator('.ant-select[aria-label="全市场范围"]'),
      ).toBeVisible();
      const post = page.waitForRequest(
        (r) => r.url().endsWith("/plans/" + code) && r.method() === "PUT",
      );
      await drawer.getByRole("button", { name: "保存配置" }).click();
      const parts = (await post).postDataJSON().parts;
      expect(parts[code === "live" ? "quotes" : "universe"].datasets).toEqual([
        name,
      ]);
      const ds = Object.values(parts).flatMap((p: any) => p.datasets);
      expect(new Set(ds).size).toBe(ds.length);
    } else await page.keyboard.press("Escape");
    await expect(drawer).toHaveCount(0);
  }
});
