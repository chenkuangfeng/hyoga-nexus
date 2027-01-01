import { test, expect } from "@playwright/test";

/** 使用无 Worker 的龙虎榜演示库，只预览计划，不保存或派发任务。 */
test("六项采集计划与动态范围预览", async ({ page }) => {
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
  await expect(page.getByText("龙虎榜模型评估", { exact: true })).toHaveCount(
    0,
  );
  await expect(page.getByText("龙虎榜每日研究", { exact: true })).toHaveCount(
    0,
  );
  await expect(page.locator("tbody tr[data-row-key]")).toHaveCount(6);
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
  await expect(page.getByRole("combobox", { name: "全市场范围" })).toBeVisible();
  await page.keyboard.press("Escape");
  // 演示库其他计划保留 CSV 导入记录，宏观计划为空白草稿。
  await page
    .locator('tr[data-row-key="other"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  await expect(page.getByLabel("执行时间")).toHaveValue("21:00");
  await all.check();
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
  await dialog.getByRole("combobox", { name: "事件索引范围" }).press("Enter");
  const optionsList = page.locator(".ant-select-item-option:visible");
  await expect(
    optionsList.filter({ hasText: /指定股票|指定板块/ }),
  ).toHaveCount(0);
  for (const label of ["龙虎榜", "每日精选"]) {
    const option = optionsList.filter({
      hasText: new RegExp("^" + label + "$"),
    });
    if ((await option.getAttribute("aria-selected")) !== "true")
      await option.click();
  }
  await dialog.getByText("采集范围", { exact: true }).first().click();
  await expect(dialog.getByLabel("事件索引龙虎榜交易日数")).toHaveValue("5");
  await expect(dialog.getByText(/采集管理 → 全局配置/)).toBeVisible();
  const estimate = page.waitForRequest(
    (r) =>
      r.url().endsWith("schedules/estimate") &&
      r.postDataJSON().rules?.["事件索引"]?.pools.includes("picks"),
  );
  await page.getByText("预览采集范围").click();
  expect((await estimate).postDataJSON().rules["事件索引"]).toMatchObject({
    scope: "mix",
    pools: ["watch", "dragon", "picks"],
  });
  await expect(page.getByText(/事件索引.*水位覆盖/).first()).toBeVisible();
  await page.keyboard.press("Escape");
  await page.goto(url + "/#/tasks");
  await page.locator('.ant-select[aria-label="按计划任务筛选日志"]').click();
  const options = page.locator(".ant-select-item-option");
  await expect(options).toHaveCount(7);
  await expect(options.filter({ hasText: "龙虎榜每日研究" })).toHaveCount(0);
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
  await drawer.getByText("固定间隔", { exact: true }).click();
  await drawer.getByRole("button", { name: "2小时" }).click();
  await expect(drawer.getByLabel("间隔数值")).toHaveValue("2");
  await drawer.getByText("每周指定日", { exact: true }).click();
  await drawer.getByRole("checkbox", { name: "周三" }).check();
  await drawer.getByLabel("执行时间").fill("08:15");
  await expect(drawer.getByText(/预计触发/)).toBeVisible();
  const all = drawer.getByRole("checkbox", {
    name: "行业成员全部目录成员",
  });
  for (const name of ["行业成员", "概念成员", "行业成员（个股反查）", "概念成员（个股反查）"])
    await drawer.getByRole("checkbox", { name, exact: true }).check();
  await expect(drawer.getByText("同花顺（固定）").first()).toBeVisible();
  await all.check();
  await expect(
    drawer.getByRole("checkbox", { name: "板块目录" }),
  ).toBeChecked();
  await expect(
    drawer
      .getByRole("row")
      .filter({ hasText: "行业成员" })
      .getByRole("combobox", { name: "industry对象" }),
  ).toHaveCount(0);
  await expect(drawer.getByText(/沪深300 · 000300/).first()).toBeVisible();
  await all.uncheck();
  const concepts = drawer.getByRole("checkbox", {
    name: "概念成员全部目录成员",
  });
  await concepts.check();
  await concepts.uncheck();
  for (const [label, example] of [
    ["行业", "银行"],
    ["概念板块", "人工智能"],
  ]) {
    await drawer
      .getByRole("button", { name: new RegExp("选择" + label + " ·") })
      .click();
    const dialog = page.getByRole("dialog", { name: "选择" + label });
    await dialog.getByLabel("搜索" + label).fill(example);
    await dialog.getByLabel("搜索" + label).press("Enter");
    await dialog.getByRole("button", { name: /确定/ }).click();
    await expect(dialog).toBeHidden();
  }
  await all.check();
  await drawer
    .getByRole("row")
    .filter({ hasText: "指数成分权重" })
    .locator('.ant-select[aria-label="指数选择"]')
    .click();
  await page
    .locator(".ant-select-item-option")
    .filter({ hasText: "中证1000" })
    .click();
  await page.keyboard.press("Escape");
  const req = page.waitForRequest(
    (r) => r.url().endsWith("/plans/base") && r.method() === "PUT",
  );
  await drawer.getByRole("button", { name: "保存配置" }).click();
  const body = (await req).postDataJSON();
  expect(body).toMatchObject({
    schedule_type: "cron",
    config: { expression: "15 8 * * 1,3" },
  });
  const parts = body.parts;
  expect(parts.boards.targets.index).toContain("000852");
  expect(parts.boards.datasets).toEqual(expect.arrayContaining([
    "同花顺行业成员", "同花顺概念成员", "同花顺个股行业", "同花顺个股概念",
  ]));
  expect(parts.boards.all_boards).toEqual(["同花顺行业成员"]);
  expect(parts.boards.targets.ths_concept).toContain("人工智能");
  expect(parts.reference.datasets).toContain("同花顺板块目录");
  await page.unrouteAll({ behavior: "wait" });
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
    const scopes = drawer.locator('tbody .ant-select[aria-label$="范围"]');
    for (const stock of await scopes.all()) {
      if (code === "finance") {
        for (const pool of ["我的自选", "龙虎榜", "每日精选"])
          await expect(stock).toContainText(pool);
      } else await expect(stock).toContainText("全市场");
    }
    if (code === "finance" || code === "live") {
      const name = code === "finance" ? "利润表" : "分钟";
      const stock = drawer.locator('.ant-select[aria-label="' + name + '范围"]');
      await stock.locator("input").press("Enter");
      const label = code === "finance" ? "全市场" : "我的自选";
      await page.locator(".ant-select-item-option:visible")
        .filter({ hasText: new RegExp("^" + label + "$") }).click({ timeout: 6000 });
      await page.keyboard.press("Escape");
      await expect(stock).toContainText(label);
      await expect(stock).not.toContainText(code === "finance" ? "我的自选" : "全市场");
    }
    const post = page.waitForRequest(
      (r) => r.url().endsWith("/plans/" + code) && r.method() === "PUT",
    );
    await drawer.getByRole("button", { name: "保存配置" }).click();
    const parts = (await post).postDataJSON().parts;
    if (code === "live") {
      expect(parts.quotes.datasets).toEqual(["行情快照"]);
      expect(parts.realtime.rules["分钟"].scope).toBe("inherit");
    }
    if (code === "close") expect(parts.universe.datasets).toContain("日线");
    if (code === "finance") expect(parts.reports.rules["利润表"].scope).toBe("market");
    if (code === "base") expect(parts.boards.rules["同花顺个股行业"].scope).toBe("market");
    const ds = Object.values(parts).flatMap((p: any) => p.datasets);
    expect(new Set(ds).size).toBe(ds.length);
    await expect(drawer).toHaveCount(0);
  }
});

test("组合独立设置上榜窗口，重复范围行内多选后统一保存", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  test.setTimeout(60000);
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.route("**/api/v1/workspace", async (route) => {
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({ response });
    const json = await response.json();
    for (const t of json.schedules) {
      if (t.code === "realtime")
        t.collection = {
          datasets: ["行情快照", "分钟"],
          source: "auto",
          years: 3,
          rules: { 分钟: { scope: "union" } },
        };
      if (t.code === "quotes")
        t.collection = {
          datasets: ["行情快照"],
          source: "auto",
          years: 1,
          exchanges: ["SH", "SZ"],
        };
    }
    await route.fulfill({ json });
  });
  await page.route("**/api/v1/plans/live", (r) =>
    r.fulfill({ json: { ok: true } }),
  );
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page
    .locator('tr[data-row-key="live"]')
    .getByRole("button", { name: /配\s*置/ })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("分钟龙虎榜交易日数", { exact: true }).fill("8");
  await expect(
    dialog.locator('.ant-select[aria-label="盘中间隔"]'),
  ).toContainText("5 分钟");
  await expect(dialog.getByText(/请选择要保留|已保存多个范围/)).toHaveCount(0);
  await dialog.locator('.ant-select[aria-label="行情快照范围"]').click();
  for (const label of ["我的自选", "龙虎榜", "每日精选"]) {
    if (
      label === "龙虎榜" &&
      !(await page.locator(".ant-select-item-option:visible").count())
    )
      await dialog.locator('.ant-select[aria-label="行情快照范围"]').click();
    await page
      .locator(".ant-select-item-option:visible")
      .filter({ hasText: new RegExp("^" + label + "$") })
      .click();
  }
  await dialog.getByText("采集范围", { exact: true }).first().click();
  const req = page.waitForRequest(
    (r) => r.url().endsWith("/plans/live") && r.method() === "PUT",
  );
  await dialog.getByRole("button", { name: "保存配置" }).click();
  const parts = (await req).postDataJSON().parts;
  expect(parts.quotes).toBeUndefined();
  expect(parts.realtime.rules["行情快照"]).toMatchObject({
    scope: "mix",
    pools: ["watch", "dragon", "picks"],
  });
  expect(parts.realtime.rules["分钟"].dragon_days).toBe(8);
  expect(parts.realtime.rules["分钟"].pools).toEqual([
    "watch",
    "dragon",
    "picks",
    "pending",
  ]);
  await page.unrouteAll({ behavior: "wait" });
});

test("采集管理全局配置统一保存交易日数", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.route("**/api/v1/global-settings/pools", (r) =>
    r.request().method() === "PUT"
      ? r.fulfill({ json: r.request().postDataJSON() })
      : r.continue(),
  );
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByText("采集管理", { exact: true }).first().click();
  await page.getByRole("link", { name: "全局配置" }).click();
  await expect(page.getByLabel("龙虎榜交易日数")).toHaveCount(0);
  await page.getByLabel("每日精选交易日数").fill("3");
  const req = page.waitForRequest(
    (r) => r.url().endsWith("/global-settings/pools") && r.method() === "PUT",
  );
  await page.getByRole("button", { name: "保存全局配置" }).click();
  expect((await req).postDataJSON()).toEqual({ pick_days: 3 });
  await expect(page.getByText(/已保存，下次解析/)).toBeVisible();
});

test("检查数据直接展示计划明细及补齐范围", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需独立研究测试库");
  await page.route("**/api/v1/watchlist/refresh", (r) => r.abort());
  await page.goto(url + "/#/jobs");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.locator('tr[data-row-key="close"]').getByText("检查数据").click();
  const dialog = page.getByRole("dialog", { name: /收盘行情.*检查数据/ });
  await expect(
    dialog.getByRole("columnheader", { name: "配置范围" }),
  ).toBeVisible();
  await expect(dialog.getByText("日线", { exact: true })).toHaveCount(1);
  await expect(dialog.getByText("分钟", { exact: true })).toHaveCount(0);
  await expect(dialog.getByText("补齐缺失数据").first()).toBeVisible();
});
