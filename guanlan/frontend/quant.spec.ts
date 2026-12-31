import { test, expect } from "@playwright/test";

/** 仅连接独立测试库，验证训练配置真实往返。 */
test("量化方案独立保存和提交", async ({ page }) => {
  const url = process.env.GUANLAN_QUANT_E2E_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要隔离研究库");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/quant/training");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("学习器 · task.model")).toBeVisible({
    timeout: 20000,
  });
  await page.getByPlaceholder("方案名称").fill("短线测试");
  await page.getByLabel("模型系列").fill("样本");
  await page.getByLabel("历史交易日").fill("180");
  await page.getByText("保存或更新同名方案").click();
  await expect(page.getByText("训练方案已保存")).toBeVisible();
  await page.reload();
  await page.getByRole("combobox").first().click();
  await page.getByText("短线测试", { exact: true }).last().click();
  await expect(page.getByLabel("历史交易日")).toHaveValue("180");
  await page.getByText("编辑 workflow.yaml").click();
  const yaml = page.getByLabel("工作流 YAML");
  const source = await yaml.inputValue();
  expect(source).toContain("DatasetH");
  await yaml.fill(source.replace("num_boost_round: 48", "num_boost_round: 64"));
  await page.getByRole("button", { name: "应用到表单" }).click();
  await expect(page.getByLabel("树数量 num_boost_round")).toHaveValue("64");
  const response = page.waitForResponse(
    (r) => r.url().endsWith("/quant/runs") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: /提交实验/ }).click();
  const created = await response;
  expect(created.status(), await created.text()).toBe(202);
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
  await page.getByText("编辑 workflow.yaml").click();
  const yaml = page.getByLabel("工作流 YAML");
  const config = await yaml.inputValue();
  expect(config).toContain("TopkDropoutStrategy");
  await yaml.fill(config.replace("n_drop: 2", "n_drop: 3"));
  await page.getByRole("button", { name: "应用到表单" }).click();
  await expect(page.getByLabel("每日最多替换 n_drop")).toHaveValue("3");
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
