import { test, expect } from "@playwright/test";

/** 仅连接独立测试库，验证训练配置真实往返。 */
test("数据集关联、分组模型编辑和训练", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const name = "训练" + Date.now();
  await page.goto(url + "/#/quant/datasets");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建数据集" }).click();
  await page.getByLabel("数据集名称").fill(name);
  await page.getByLabel("股票范围").press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "指定股票" })
    .click();
  await page.getByLabel("证券代码").fill("SH.600000");
  await page.getByLabel("证券代码").press("Enter");
  await page.getByLabel("历史交易日").fill("180");
  await page.getByRole("button", { name: "保存数据集版本" }).click();
  const row = page.getByRole("row").filter({ hasText: name });
  await row.getByRole("button", { name: "创建模型" }).click();
  await page.getByLabel("模型名称").fill(name);
  await page.getByLabel("训练方式").press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "按股票训练" })
    .click();
  await expect(page.getByLabel("训练范围")).toHaveCount(0);
  await page.getByRole("button", { name: /^保\s*存$/ }).click();
  await expect(page.getByText("模型已保存")).toBeVisible();
  await page.goto(url + "/#/quant/models");
  await page.getByRole("tab", { name: "模型对比" }).click();
  await page.getByRole("tab", { name: "模型列表" }).click();
  await row.getByRole("button", { name: /编\s*辑/ }).click();
  await expect(page.getByText(/180 个交易日/)).toBeVisible();
  await expect(page.getByLabel("历史交易日")).toHaveCount(0);
  await page.getByText("高级参数").click();
  await page.getByText("编辑 workflow.yaml").click();
  const yaml = page.getByLabel("工作流 YAML");
  const source = await yaml.inputValue();
  expect(source).toContain("DatasetH");
  await yaml.fill(source.replace("num_boost_round: 48", "num_boost_round: 64"));
  await page.getByRole("button", { name: "应用到表单" }).click();
  await expect(page.getByLabel("树数量 num_boost_round")).toHaveValue("64");
  const pending = page.waitForResponse((r) =>
    r.url().includes("/definitions?edit=true&train=true"),
  );
  await page.getByRole("button", { name: "保存并训练" }).click();
  const res = await pending;
  expect(res.ok(), await res.text()).toBeTruthy();
  const job = (await res.json()).id;
  await page.getByRole("button", { name: name + " #" + job }).click();
  await expect(page.getByText(/研究结果 #/)).toBeVisible();
  expect(errors).toEqual([]);
});

/** 用本地样例报告检查曲线、参数表和成交页签；训练和成交计算由后端专项用例验证。 */
test("组合配置与绩效报告", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const job = {
    id: 81,
    state: "done",
    request: {
      params: { kind: "portfolio", version: 7, end: "2023-04-30", days: 180 },
      rules: { include_bj: false },
    },
  };
  await page.route("**/api/v1/quant", (r) =>
    r.fulfill({
      json: {
        models: [
          {
            id: 7,
            scope: "market:样本",
            learning: { horizon: 5, target: "excess", features: ["ROC5"] },
          },
        ],
        jobs: [job],
        factors: {},
        plans: [],
        scenes: [],
        base: [],
      },
    }),
  );
  const metric = {
    net: 0.01,
    drawdown: 0.04,
    fees: 20,
    blocked: 2,
    filled: 1,
    sharpe: 1.2,
    volatility: 0.2,
    monthly: { "2023-04": 0.01 },
    grid: [{ topk: 10, n_drop: 2, fees: 20, net: 0.01, drawdown: 0.04 }],
    trades: [["2023-04-27", "SH.600000", "买入", 10000, 10]],
    periods: [],
    curve: [
      { day: "2023-04-27", nav: 0.96, drawdown: -0.04 },
      { day: "2023-04-28", nav: 1.01, drawdown: 0 },
    ],
  };
  await page.route("**/api/v1/quant/runs/81", (r) =>
    r.fulfill({ json: { ...job, result: { version: 7, metric } } }),
  );
  await page.goto(url + "/#/quant/backtests");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建回测", exact: true }).click();
  await page.getByRole("combobox", { name: "研究方式" }).press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "信号回测" })
    .click();
  await page.getByText("编辑 workflow.yaml").click();
  const yaml = page.getByLabel("工作流 YAML");
  const config = await yaml.inputValue();
  expect(config).toContain("TopkDropoutStrategy");
  await yaml.fill(config.replace("n_drop: 2", "n_drop: 3"));
  await page.getByRole("button", { name: "应用到表单" }).click();
  await expect(page.getByLabel("每日最多替换 n_drop")).toHaveValue("3");
  await expect(
    page.getByRole("dialog").getByRole("button", { name: /#81/ }),
  ).toHaveCount(0);
  await expect(page.getByRole("dialog", { name: /Qlib 工作流/ })).toHaveCount(
    0,
  );
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: /#81/ }).click();
  await expect(page.getByRole("img", { name: "每日净值" })).toBeVisible();
  await page.getByRole("tab", { name: "参数对比" }).click();
  await expect(
    page.getByRole("columnheader", { name: "n_drop" }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "成交明细" }).click();
  await expect(page.getByText("SH.600000")).toBeVisible();
  expect(errors).toEqual([]);
});

test("默认收起，策略库和新建回测独立", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("研究对象").first()).toBeVisible();
  await expect(page.locator(".ant-steps")).toHaveCount(0);
  await expect(page.locator(".ant-menu-submenu-open")).toHaveCount(0);
  await page.getByText("量化研究", { exact: true }).first().click();
  await page.getByText("策略库", { exact: true }).first().click();
  await page.getByRole("tab", { name: "参数优化" }).click();
  await expect(page.getByRole("button", { name: "新建优化" })).toBeVisible();
  await page.getByRole("tab", { name: "策略版本" }).click();
  await page.getByRole("button", { name: "新建策略", exact: true }).click();
  const name = "回放" + Date.now();
  await page.getByRole("combobox", { name: "选股模板" }).press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "低波动动量" })
    .click();
  await page.getByRole("button", { name: "载入模板并覆盖草稿" }).click();
  await expect(page.getByLabel("策略名称")).toHaveValue("低波动动量");
  await page.getByLabel("策略名称").fill(name);
  await page.getByText("添加条件", { exact: true }).first().click();
  await page.getByText("保存为新版本").click();
  await expect(page.getByText(/已保存版本/)).toBeVisible();

  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toBeVisible();
  await expect(row.getByRole("button", { name: /回\s*测/ })).toHaveCount(0);
  await row.getByRole("button", { name: /编\s*辑/ }).click();
  await expect(page.getByLabel("策略名称")).toHaveValue(name);
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("button", { name: "新建策略" }).click();
  await expect(page.getByLabel("策略名称")).toHaveValue("");
  await page.keyboard.press("Escape");
  await page.goto(url + "/#/quant/backtests");
  await page.getByRole("button", { name: "新建回测", exact: true }).click();
  await page.getByLabel("策略版本").click();
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: name })
    .first()
    .click();
  await expect(page.getByText(new RegExp(name)).last()).toBeVisible();
  const response = page.waitForResponse(
    (r) => r.url().endsWith("/quant/runs") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "运行回测" }).click();
  const result = await response;
  expect(result.status(), await result.text()).toBe(202);
  expect(errors).toEqual([]);
});

/** 仅用于预先在隔离库运行过两份同口径日线策略的验收环境。 */
test("历史策略报告、成交图和版本对比", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(
    !url || !password || !process.env.GUANLAN_QUANT_REPORT_FIXTURES,
    "需要隔离回测记录",
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant/backtests");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("button", { name: /#\d+ 策略回测/ }).first(),
  ).toBeVisible();
  const original = page.getByRole("button", { name: /#1 策略回测/ }).first();
  while (!(await original.isVisible())) {
    const next = page.locator(
      ".ant-table-pagination .ant-pagination-next:not(.ant-pagination-disabled)",
    );
    await expect(next).toBeVisible();
    const active = page.locator(
      ".ant-table-pagination .ant-pagination-item-active",
    );
    const before = await active.innerText();
    await next.click();
    await expect(active).not.toHaveText(before);
  }
  await original.click();
  await expect(page.getByRole("img", { name: "每日净值" })).toBeVisible();
  for (const label of [
    "历史持仓",
    "公司行动",
    "基准对照",
    "市场环境",
    "订单与拒单",
    "个股分析",
  ]) {
    await page.getByRole("tab", { name: label, exact: true }).click();
  }
  await expect(page.getByRole("img", { name: "个股交易日线" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: "回测对比", exact: true }).click();
  await page.getByRole("dialog").getByRole("combobox").first().click();
  for (const id of [1, 2])
    await page
      .locator(".ant-select-item-option-content")
      .filter({ hasText: "#" + id + " ·" })
      .first()
      .click();
  await page.keyboard.press("Escape");
  await expect(page.getByText("复制参数", { exact: true })).toHaveCount(2);
  await expect(
    page.getByRole("dialog").getByRole("button", { name: /#1 策略回测/ }),
  ).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("数据集版本、中文释义与标准研究入口", async ({ page }) => {
  test.setTimeout(60000);
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant/datasets");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建数据集", exact: true }).click();
  const name = "样本集" + Date.now();
  await page.getByLabel("数据集名称").fill(name);
  await expect(page.getByText("学习器 · task.model")).toHaveCount(0);
  await page.getByLabel("历史交易日").fill("225");
  const saved = page.waitForResponse((r) =>
    r.url().endsWith("/quant/datasets"),
  );
  await page.getByRole("button", { name: "保存数据集版本" }).click();
  const res = await saved;
  expect(res.status(), await res.text()).toBe(201);
  await expect(page.getByText(new RegExp(name)).last()).toBeVisible();
  await page
    .getByRole("row")
    .filter({ hasText: name })
    .getByRole("button", { name: /编\s*辑/ })
    .click();
  await expect(page.getByLabel("数据集名称")).toHaveValue(name);
  await expect(page.getByLabel("历史交易日")).toHaveValue("225");
  await page.getByLabel("历史交易日").fill("226");
  await page.getByRole("button", { name: "保存数据集版本" }).click();
  const versions = page.getByRole("row").filter({ hasText: name });
  await expect(versions).toHaveCount(2);
  await expect(versions.first()).toContainText("226");
  await expect(versions.last()).toContainText("225");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goto(url + "/#/quant/models");
  await page.getByRole("button", { name: "新建模型", exact: true }).click();
  await page.getByLabel("模型名称").fill("独立模型");
  await page.getByRole("combobox", { name: "关联数据集" }).press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: name })
    .first()
    .click();
  await expect(page.getByText(/226 个交易日/)).toBeVisible();
  await expect(page.getByLabel("模型名称")).toHaveValue("独立模型");
  await page.goto(url + "/#/quant/factors");
  await page
    .getByPlaceholder("搜索中文说明、编号、来源或公式")
    .fill("20 个交易日前的收盘价除以今日收盘价，比值");
  await expect(
    page.getByRole("cell", { name: "ROC20", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("龙虎榜实验", { exact: true })).toHaveCount(0);
  await page.goto(url + "/#/quant/factors");
  await page.getByRole("tab", { name: "分析记录", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  await expect(page.getByText(/联合检验/).first()).toBeVisible();
  await expect(page.getByRole("tab", { name: "龙虎榜事件" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByText("历史样本分析", { exact: true }).click();
  await expect(page.getByText("选择已发布报告")).toBeVisible();
  expect(errors).toEqual([]);
});

test("特征选择草稿、周期矩阵、公式和诊断任务", async ({ page }) => {
  test.setTimeout(80000);
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant/datasets");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建数据集", exact: true }).click();
  const button = (name: RegExp) => page.getByRole("button", { name });
  const picker = button(/选择特征/);
  await picker.click();
  await button(/^清\s*空$/).click();
  await button(/^取\s*消$/).click();
  await expect(picker).toContainText("20/360");
  await picker.click();
  await button(/^清\s*空$/).click();
  await button(/^追\s*加$/).click();
  await button(/^追\s*加$/).click();
  await expect(page.getByText("已选 20 / 360")).toBeVisible();
  await button(/^排\s*除$/).click();
  await expect(page.getByText("已选 0 / 360")).toBeVisible();
  await page.getByRole("tab", { name: "周期矩阵" }).click();
  await page.getByRole("checkbox", { name: "ROC整行", exact: true }).check();
  await expect(page.getByText("已选 5 / 360")).toBeVisible();
  await page.getByRole("tab", { name: "自定义公式" }).click();
  const code = "Q" + Date.now();
  await page.getByLabel("特征编号").fill(code);
  await page.getByLabel("中文说明").fill("实体收益");
  await button(/校验并预览/).click();
  await expect(page.getByText(/合成行情/)).toBeVisible();
  await button(/保存到因子中心并选中/).click();
  await expect(page.getByText("已选 6 / 360")).toBeVisible();
  await page.getByPlaceholder("新组合名称").fill(code);
  await button(/另存为因子组合/).click();
  await expect(page.getByText(/已保存组合/)).toBeVisible();
  await button(/确认选择/).click();
  await expect(picker).toContainText("6/360");
  const submit = page.waitForResponse(
    (r) => r.url().endsWith("/quant/runs") && r.request().method() === "POST",
  );
  // 真实提交后用固定报告验证展示与移除，Worker 计算另由后端隔离库覆盖。
  const keys = [
    "ROC5",
    "ROC10",
    "ROC20",
    "ROC30",
    "ROC60",
    "X." + code + "=(close-open)/open",
  ];
  await page.route("**/quant/runs/*", (route) =>
    route.fulfill({
      json: {
        state: "done",
        result: {
          window: "固定训练段",
          start: "2024-01-01",
          end: "2024-02-01",
          observations: 100,
          sample: 100,
          memory: 2400,
          labels: ["样本"],
          rows: keys.map((key, i) => ({
            key,
            flags: i ? [] : ["常量"],
            coverage: 1,
            preview: [1],
          })),
          matrix: keys.map((_, i) => keys.map((_, j) => (i === j ? 1 : 0))),
        },
      },
    }),
  );
  await button(/特征诊断/).click();
  const r = await submit;
  expect(r.status(), await r.text()).toBe(202);
  expect(r.request().postDataJSON().learning.features).toEqual(keys);
  await expect(page.getByText(/训练段特征诊断/)).toBeVisible();
  await page.getByText(/相关性热力图/).click();
  await expect(page.getByText("相关系数", { exact: true })).toBeVisible();
  await button(/选择异常列/).click();
  await button(/移除已选 1 项/).click();
  await page.locator(".ant-popconfirm .ant-btn-primary").click();
  await expect(picker).toContainText("5/360");
  expect(errors).toEqual([]);
});

test("策略批量选择保留原权重并限制列数", async ({ page }) => {
  test.setTimeout(60000);
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  await page.goto(url + "/#/quant/strategies");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建策略", exact: true }).click();
  await page.getByLabel("策略名称").fill("批量" + Date.now());
  const picker = page.getByRole("button", { name: "批量选特征" });
  await picker.click();
  await page.getByRole("combobox", { name: "特征模板" }).press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "Alpha158" })
    .click();
  await page.getByRole("button", { name: /替\s*换/ }).click();
  await expect(page.getByText(/当前最多 60 项/)).toBeVisible();
  const search = page.getByPlaceholder("搜索中文说明、编号、来源或公式");
  await search.fill("ROC20");
  await page.getByRole("checkbox", { name: /^ROC20/ }).check();
  const ok = page.getByRole("button", { name: "确认选择" });
  await ok.click();
  const weight = page.locator("#weights_0_weight");
  await weight.fill("-2");
  await weight.blur();
  await picker.click();
  await search.fill("ROC10");
  await page.getByRole("checkbox", { name: /^ROC10/ }).check();
  await ok.click();
  await expect(weight).toHaveValue("-2");
  const saved = page.waitForResponse(
    (r) =>
      r.url().endsWith("/quant/recipes") && r.request().method() === "POST",
  );
  await page.getByText("保存为新版本").click();
  const res = await saved;
  expect(res.ok(), await res.text()).toBeTruthy();
  expect(res.request().postDataJSON().weights).toEqual([
    { field: "ROC20", weight: -2 },
    { field: "ROC10", weight: 1 },
  ]);
});

test("因子治理、候选消融与研究菜单", async ({ page }) => {
  test.setTimeout(60000);
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant/factors");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page
    .getByPlaceholder("搜索中文说明、编号、来源或公式")
    .fill("A360.CLOSE20");
  await expect(page.getByText("同义 ROC20", { exact: true })).toBeVisible();
  await page.goto(url + "/#/quant/factors");
  await page.getByRole("tab", { name: "分析记录", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  await page.getByRole("combobox", { name: "研究方式" }).press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "候选挖掘" })
    .click();
  await expect(page.getByText("在 Nexus 对话创建")).toBeVisible();
  await page.getByLabel("股票范围").press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "龙虎榜" })
    .click();
  await page.getByLabel("最近交易日数").fill("9");
  const picker = page.getByRole("button", { name: "选择特征" });
  await picker.click();
  await page
    .getByPlaceholder("搜索中文说明、编号、来源或公式")
    .fill("A360.CLOSE20");
  await page.getByRole("checkbox", { name: /A360.CLOSE20/ }).check();
  await page.getByRole("button", { name: /去重及去常量/ }).click();
  await page.getByRole("button", { name: "确认选择" }).click();
  await expect(picker).toContainText("3/12");
  const stats = {
    ic: 0.02,
    n: 40,
    coverage: 1,
    icir: 0.1,
    positive: 0.55,
    turnover: 0.15,
    spread: 0.01,
    layers: [0, 0, 0, 0, 0.01],
  };
  await page.route("**/quant/runs/*", (route) =>
    route.fulfill({
      json: {
        state: "done",
        request: { params: { kind: "mine" } },
        result: {
          combination: 0.04,
          tried: 3,
          boundary: "2025-01-01",
          through: "2025-02-01",
          horizon: 5,
          rows: [
            {
              key: "ROC5",
              development: stats,
              holdout: stats,
              increment: 0.02,
              removed: 0.02,
              status: "未触发",
            },
          ],
        },
      },
    }),
  );
  const posted = page.waitForResponse(
    (r) => r.url().endsWith("/quant/runs") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "运行候选消融" }).click();
  const response = await posted;
  expect(response.status(), await response.text()).toBe(202);
  expect(response.request().postDataJSON().kind).toBe("mine");
  expect(response.request().postDataJSON().pool).toMatchObject({
    scope: "dragon",
    dragon_days: 9,
  });
  await page
    .getByRole("button", {
      name: new RegExp("#" + (await response.json()).id + " 候选挖掘"),
    })
    .click();
  await expect(page.getByText(/留出段等权秩组合/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  for (const [key, title] of [
    ["study", "对比因子"],
    ["diagnostic", "检查特征质量"],
    ["monitor", "检查近期表现"],
  ]) {
    await page.getByRole("combobox", { name: "研究方式" }).press("Enter");
    await page
      .locator(".ant-select-item-option-content")
      .filter({
        hasText:
          key === "study"
            ? "因子对比"
            : key === "monitor"
              ? "因子监控"
              : "特征诊断",
      })
      .click();
    await expect(page.getByRole("button", { name: title })).toBeVisible();
  }
  expect(errors).toEqual([]);
});

/** 用固定订阅验证编辑、取消和新建之间的表单隔离，不写入用户配置。 */
test("信号中心从列表编辑订阅，取消后新建使用默认值", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  await page.route("**/api/v1/quant", (r) =>
    r.fulfill({
      json: {
        jobs: [],
        factors: {},
        plans: [],
        base: [],
        models: [{ id: 8, active: true, scope: "market:样本" }],
        scenes: [
          {
            name: "盘后观察",
            scope: "market:样本",
            topk: 16,
            automatic: true,
            contract: { target: "excess", horizon: 5 },
          },
        ],
      },
    }),
  );
  await page.goto(url + "/#/quant/signals");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("tab", { name: "模型订阅", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page
    .getByRole("row")
    .filter({ hasText: "盘后观察" })
    .getByRole("button", { name: /编\s*辑/ })
    .click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByRole("textbox")).toHaveValue("盘后观察");
  await expect(drawer.getByRole("spinbutton")).toHaveValue("16");
  await drawer.getByRole("button", { name: "关闭" }).click();
  await expect(drawer).toHaveCount(0);
  await page.getByRole("button", { name: "新建订阅" }).click();
  await expect(drawer.getByRole("textbox")).toHaveValue("");
  await expect(drawer.getByRole("spinbutton")).toHaveValue("10");
});

test("组合模板保存权重、分析关联和策略复用", async ({ page }) => {
  test.setTimeout(60000);
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const name = "趋势组合" + Date.now();
  await page.goto(url + "/#/quant/factors");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("tab", { name: "因子组合", exact: true }).click();
  await page.getByRole("button", { name: /趋势突破/ }).click();
  await page.getByLabel("组合名称").fill(name);
  await page.getByLabel("RSV20 权重").fill("-3");
  await page.getByLabel("RSV20 权重").blur();
  const save = page.waitForResponse((r) => r.url().endsWith("/quant/recipes"));
  await page.getByText("保存为新版本").click();
  const response = await save;
  expect(response.ok(), await response.text()).toBeTruthy();
  const id = (await response.json()).id;
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toContainText("观察区间高位");
  await row.getByRole("button", { name: /^分\s*析$/ }).click();
  const job = page.waitForResponse((r) => r.url().endsWith("/quant/runs"));
  await page.getByRole("button", { name: "运行候选消融" }).click();
  const run = await job;
  expect(run.status(), await run.text()).toBe(202);
  expect(run.request().postDataJSON().set_id).toBe(id);
  await page.getByRole("tab", { name: "因子组合", exact: true }).click();
  await row.getByRole("button", { name: "分析记录" }).click();
  await expect(page.getByRole("dialog")).toContainText("因子组合 #" + id);
  await page.goto(url + "/#/quant/strategies");
  await page.getByRole("button", { name: "新建策略" }).click();
  await page.getByRole("button", { name: "批量选特征" }).click();
  await page.getByRole("combobox", { name: "特征模板" }).fill(name);
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: name })
    .click();
  await page.getByRole("button", { name: /替\s*换/ }).click();
  await page.getByRole("button", { name: "确认选择" }).click();
  await expect(page.locator("#weights_0_weight")).toHaveValue("-3");
});

test("目录跨搜索选列，创建数据集和组合", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  await page.goto(url + "/#/quant/factors");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  for (const key of ["ROC5", "MA20"]) {
    await page.getByPlaceholder("搜索中文说明、编号、来源或公式").fill(key);
    await page
      .getByRole("row")
      .filter({ has: page.getByRole("cell", { name: key, exact: true }) })
      .getByRole("checkbox")
      .check();
  }
  await page.getByRole("button", { name: "加入数据集" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByRole("button", { name: "选择特征" })).toContainText(
    "2/360",
  );
  await drawer.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("button", { name: "创建组合" }).click();
  await expect(drawer.getByLabel("ROC5 权重")).toHaveValue("1");
  await expect(drawer.getByLabel("MA20 权重")).toHaveValue("1");
});

test("龙虎榜窗口保存在数据集版本", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  await page.goto(url + "/#/quant/datasets");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "新建数据集" }).click();
  const name = "上榜" + Date.now();
  await page.getByLabel("数据集名称").fill(name);
  await page.getByLabel("股票范围").press("Enter");
  await page
    .locator(".ant-select-item-option-content")
    .filter({ hasText: "龙虎榜" })
    .click();
  await expect(page.getByLabel("最近交易日数")).toHaveValue("5");
  await page.getByLabel("最近交易日数").fill("7");
  await page.getByRole("button", { name: "保存数据集版本" }).click();
  await expect(page.getByRole("row").filter({ hasText: name })).toContainText(
    "龙虎榜 · 近 7 个交易日",
  );
});
