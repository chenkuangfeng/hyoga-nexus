import { expect, test } from "@playwright/test";

/** 配合 test_dragon.seed 的隔离库快照，验证发布版和历史回放。 */
test("龙虎榜研究与相似案例", async ({ page }) => {
  test.setTimeout(80000);
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/dragon/picks");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("样本题材", { exact: true })).toBeVisible();
  await page.locator(".ant-table-row-expand-icon").first().click();
  await expect(
    page.getByRole("columnheader", { name: "相似日期", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/#\/dragon\/picks$/);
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

test("席位分析单入口与席位看板", async ({ page }) => {
  const url = process.env.GUANLAN_DRAGON_URL,
    password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  await page.goto(url + "/#/overview");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page
    .locator(".ant-menu-submenu-title")
    .getByText("龙虎榜研究", { exact: true })
    .click();
  const menu = page.locator(".ant-menu");
  for (const name of ["龙虎榜总览", "龙虎榜跟踪"])
    await expect(menu.getByRole("link", { name }).first()).toBeVisible();
  await menu.getByRole("link", { name: "席位分析" }).first().click();
  await page.getByPlaceholder("搜索游资名、营业部或席位代码").fill("样本A");
  const row = page.locator('tr[data-row-key="A"]');
  await expect(row).toContainText("15 个样本");
  await row.click();
  await page.getByRole("button", { name: "详细分析" }).click();
  const panel = page.getByRole("dialog");
  await expect(panel.getByText("净买后表现", { exact: true })).toBeVisible();
  await expect(panel.getByText("T+10", { exact: true })).toBeVisible();
  await expect(panel.getByText("最近参与记录", { exact: true })).toBeVisible();
  await panel.getByText(/游资名与标注依据/).click();
  await panel.getByLabel("游资名或机构简称").fill("示例游资");
  await panel.getByLabel("依据", { exact: true }).fill("隔离测试");
  await panel.getByRole("button", { name: "保存标注" }).click();
  await expect(row).toContainText("示例游资");
  await panel
    .getByRole("button", { name: /SH\.600001/ })
    .first()
    .click();
  await expect(page.getByText("规则综合分", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "个股游资", exact: true }).click();
  const detail = page.locator(".stock-evidence");
  await expect(detail.getByText(/买入席位 · 原始披露/)).toBeVisible();
  await expect(detail.getByText(/卖出席位 · 原始披露/)).toBeVisible();
  await expect(detail.getByText("最大席位买入占比")).toBeVisible();
  await expect(detail.getByText(/无法判断是否离场/)).toBeVisible();
  await page
    .getByRole("dialog", { name: "个股游资" })
    .locator(".ant-drawer-close")
    .click();
  for (const name of ["资金流向", "财务估值", "资讯公告", "总览"]) {
    await page
      .locator(".stock-study")
      .getByRole("tab", { name, exact: true })
      .click();
    await expect(
      page.locator(".stock-study").getByRole("tab", { name, exact: true }),
    ).toHaveAttribute("aria-selected", "true");
  }
  await page.getByText("返回游资看板").click();
  await expect(panel).toBeVisible();
});

/** 只改写隔离样例的最新一日，核对减仓提示和历史日期切换。 */
test("席位分析后续净卖不推断清仓", async ({ page }) => {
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
  await page.getByRole("button", { name: "详细分析" }).click();
  await page.getByText("后续净卖", { exact: true }).click();
  await expect(page.getByText("规则综合分", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "个股游资", exact: true }).click();
  const detail = page.locator(".stock-evidence");
  await expect(detail.getByText(/存在减仓迹象/)).toBeVisible();
  await expect(detail.getByText(/无法确认清仓/)).toBeVisible();
  await expect(detail.getByText("50.0%", { exact: true })).toBeVisible();
});

/** 使用本地模拟响应验证资料列表，避免触及个人关注记录。 */
test("席位分析筛选、关注与席位抽屉", async ({ page }) => {
  const url = process.env.GUANLAN_PREVIEW_URL;
  test.skip(!url, "需提供本地前端预览服务");
  test.setTimeout(90000);
  let recognized = false;
  const following = new Set<string>();
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const profiles = ["样本甲", "样本乙"].map((label, i) => ({
    code: "S" + i,
    label: (i ? "游资：" : "机构：") + label,
    recent: [
      { symbol: "SH.600001", name: "测试股份", day: "2026-12-25", net: 100 },
    ],
    name: "样本营业部" + i,
    score: 82,
    direction: "偏净买",
    styles: ["首板偏好"],
    active: 10 + i,
    stocks: 8,
    count: 15,
    known: 14,
    buys: 12,
    day: "2026-12-25",
    performance: [{ period: 5, positive: 0.6, samples: 10, eligible: 12 }],
  }));
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const { pathname, searchParams } = new URL(req.url());
    if (pathname.endsWith("/workspace"))
      return route.fulfill({
        json: { jobs: [], credentials: [], audit: [] },
      });
    if (pathname.endsWith("/dragon/recognize")) {
      expect(req.method()).toBe("POST");
      expect(req.postDataJSON()).toEqual({
        market: "SH",
        day: "2026-12-25",
        window: 20,
      });
      recognized = true;
      return route.fulfill({
        json: {
          total: 2,
          institutions: 1,
          source: "在线名录",
          directory_day: "2026-06-24",
          counts: { created: 1, protected: 1 },
          kinds: { 游资: 1 },
        },
      });
    }
    if (pathname.endsWith("/dragon/following")) {
      if (req.method() === "PUT") {
        const { code, enabled } = req.postDataJSON();
        if (enabled) following.add(code);
        else following.delete(code);
      }
      return route.fulfill({ json: [...following] });
    }
    if (searchParams.get("section") === "profiles")
      return route.fulfill({
        json: {
          profiles: profiles.map((p, i) =>
            i
              ? {
                  ...p,
                  label: recognized ? p.label : null,
                  automatic: recognized,
                  evidence: "全称匹配样本",
                }
              : p,
          ),
          days: 20,
          institutions: [
            {
              symbol: "SH.600002",
              name: "机构样本",
              active: 5,
              buy_days: 3,
              sell_days: 2,
              day: "2026-12-24",
            },
          ],
          start: "2026-12-01",
          day: "2026-12-25",
          seats: [
            3200000, -1100000, 710000, 1400000, -2100000, 600000, 1300000,
          ].map((net, i) => ({
            code: "S1",
            day: "2026-12-" + (19 + i),
            name: "样本营业部1",
            symbol: "SH.600001",
            stock_name: "测试股份",
            net,
            buy: Math.max(net, 0) + 200000,
            sell: Math.max(-net, 0) + 200000,
            reasons: ["换手"],
          })),
        },
      });
    return route.fulfill({ json: {} });
  });
  await page.goto(url! + "/#/hot-money/profiles");
  await expect(page.getByRole("heading", { name: "席位分析" })).toBeVisible({
    timeout: 25000,
  });
  const board = page.getByRole("region", { name: "席位看板" });
  await expect(board).toContainText("样本营业部1");
  await expect(board).toContainText("+401.0万");
  await expect(board.locator(".seat-trade")).toHaveCount(5);
  const left = await page
    .getByRole("region", { name: "席位目录" })
    .boundingBox();
  const right = await board.boundingBox();
  expect(left!.x + left!.width).toBeLessThan(right!.x);
  await board.getByRole("button", { name: /2026-12-25 净流入/ }).click();
  await expect(page.getByRole("dialog")).toContainText("席位披露明细");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.locator('tr[data-row-key="S0"]').click();
  await expect(board).toContainText("样本营业部0");
  await expect(board).toContainText("暂无可核验");
  await page.getByText("5日胜率", { exact: true }).click();
  await expect(board).toContainText("样本营业部1");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("样本乙")).toHaveCount(0);
  await page.getByRole("button", { name: "识别并更新席位" }).click();
  await expect(page.getByText(/新增 1，更新 0，保留 1/)).toBeVisible();
  await expect(page.getByText(/在线名录/)).toBeVisible();
  await page.getByRole("tab", { name: "机构席位" }).click();
  await expect(page.getByText("机构样本 SH.600002")).toBeVisible();
  await expect(page.getByText("5 / 20 天")).toBeVisible();
  await expect(page.locator('tr[data-row-key="S0"]')).toContainText("机构");
  await page.getByRole("tab", { name: "游资席位" }).click();
  const hotRow = page.locator('tr[data-row-key="S1"]');
  await expect(hotRow.getByText("游资", { exact: true })).toBeVisible();
  await expect(hotRow).not.toContainText("首板偏好");
  await expect(hotRow).not.toContainText("82");
  await hotRow.getByRole("button", { name: "样本乙" }).click();
  await expect(board).toContainText("样本乙");
  await board.getByRole("button", { name: "详细分析" }).click();
  await expect(page.getByRole("dialog")).toContainText("全称匹配样本");
  await expect(page.getByRole("dialog")).toContainText("游资评分 —");
  await expect(page.getByRole("dialog")).toContainText("交易风格 —");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("样本甲")).toHaveCount(0);
  await expect(board.getByText("测试股份 SH.600001").first()).toBeVisible();
  await page.getByRole("tab", { name: "全部席位" }).click();
  await expect(page.locator("tr[data-row-key]").first()).toHaveAttribute(
    "data-row-key",
    "S1",
  );
  const row = page.getByRole("row").filter({ hasText: "样本甲" });
  await row.getByRole("button", { name: "+ 关注" }).click();
  await expect(row.getByText("取消关注")).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("tab", { name: "我的关注" }).click();
  await expect(page.getByText("样本乙")).toHaveCount(0);
  await page.getByLabel("搜索席位").fill("样本乙");
  await expect(row).toHaveCount(0);
  await expect(board).toHaveCount(0);
  await page.getByRole("button", { name: /重\s*置/ }).click();
  await expect(page.getByRole("tab", { name: "我的关注" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(row).toContainText("60.0%");
  await row.getByRole("button", { name: "样本甲" }).click();
  await board.getByRole("button", { name: "详细分析" }).click();
  await expect(page.getByRole("dialog")).toContainText("净买后表现");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByLabel("搜索席位")).toBeInViewport();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await row.getByRole("button", { name: "样本甲" }).click();
  await expect(
    page.getByRole("dialog").getByRole("region", { name: "席位看板" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("全榜观察、席位证据与个股追踪", async ({ page }) => {
  const url = process.env.GUANLAN_PREVIEW_URL;
  test.skip(!url, "需本地前端");
  const day = "2026-12-25";
  const rows = [1, -1].map((i, index) => ({
    day,
    symbol: "SH.60000" + index,
    name: ["样本甲", "样本乙"][index],
    watch: i > 0,
    net: i * 200000,
    change: i * 0.08,
    industry: "电子",
    hits: 2,
    window: "单日",
    reasons: ["换手率偏离"],
    repeat: ["A"],
    gains: [0.03, null, null, null],
    kinds: ["游资标注"],
    concepts: ["芯片"],
    seats: [
      {
        name: "样本营业部",
        code: "A",
        net: i * 150000,
        window: "单日",
        buy: 200000,
        sell: 50000,
        details: [
          { side: "buy", rank: 1 },
          { side: "sell", rank: 2 },
        ],
      },
    ],
  }));
  await page.route("**/api/v1/**", (route) => {
    const { pathname: path, searchParams } = new URL(route.request().url());
    const end = searchParams.get("day") || day;
    const days = ["2026-12-22", "2026-12-24", day];
    const result = rows.map((r) => ({ ...r, day: end }));
    return route.fulfill({
      json: path.endsWith("/workspace")
        ? { jobs: [], credentials: [], audit: [] }
        : path.endsWith("/dragon/radar")
          ? {
              day: end,
              days,
              rows:
                searchParams.get("start") === "2026-12-22"
                  ? [...result, ...rows.map((r) => ({ ...r, day: days[0] }))]
                  : result,
              coverage: { SH: { days: 20, count: 2 } },
              picks: [],
            }
          : path.endsWith("/dragon/listing-days")
            ? [days[1], day]
            : path.endsWith("/dragon")
              ? { rows: [], performance: [] }
              : {},
    });
  });
  await page.goto(url + "/#/dragon/overview");
  await expect(page.getByText("当日上榜 · 2 条")).toBeVisible({timeout:25000});
  await expect(page.getByLabel("指定日期", { exact: true })).toHaveValue(day);
  await expect(page.getByText(/自选异动|上榜次数按窗口/)).toHaveCount(0);
  await expect(page.getByText("芯片")).toBeVisible();
  await expect(page.getByPlaceholder("股票、原因、行业或席位")).toHaveCount(0);
  await expect(page.getByText("每分钟读取本地")).toHaveCount(0);
  await expect(page.getByText("样本甲 SH.600000").first()).toBeVisible();
  await page.getByText("上一个", { exact: true }).click();
  await expect(page.getByLabel("指定日期", { exact: true })).toHaveValue(
    "2026-12-24",
  );
  await page.getByText("下一个", { exact: true }).click();
  await expect(page.getByLabel("指定日期", { exact: true })).toHaveValue(day);
  for (const [placeholder, date] of [["汇总开始日", "2026-12-22"], ["汇总结束日", day]]) {
    const input = page.getByPlaceholder(placeholder);
    await input.click();
    await input.fill(date);
    await input.press("Enter");
  }
  await expect(page.getByText("区间上榜明细 · 4 条")).toBeVisible();
  await expect(page.locator(".dragon-metrics strong").first()).toHaveText("2");
  await page.getByText("最新交易日").click();
  await expect(page.getByText("当日上榜 · 2 条")).toBeVisible();
  await page.getByRole("button", { name: /样本乙/ }).click();
  await expect(page.getByRole("dialog")).toContainText("样本营业部");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("买卖双榜")).toBeVisible();
  await expect(dialog.getByText("+15.0万")).toBeVisible();
  await dialog.getByText("上次上榜").click();
  await expect(dialog).toContainText("2026-12-24");
  await page.keyboard.press("Escape");
  await page.goto(url + "/#/dragon/daily");
  await expect(page.getByRole("heading", { name: "龙虎榜总览" })).toBeVisible();
  await page.goto(url + "/#/dragon/tracking");
  await expect(page.getByText("3.00%").first()).toBeVisible();
  await page.getByRole("tab", { name: "量化精选" }).click();
  await expect(page.getByPlaceholder("选择日期回放")).toBeVisible();
  await page.getByRole("tab", { name: "推荐复盘" }).click();
  await expect(page.getByText(/暂无已发布记录/)).toBeVisible();
});

test("龙虎榜总览与席位分析安全展示纯文本 500", async ({ page }) => {
  const url = process.env.GUANLAN_PREVIEW_URL;
  test.skip(!url, "需本地前端预览服务");
  await page.route("**/api/v1/**", (route) => {
    const { pathname, searchParams } = new URL(route.request().url());
    if (pathname.endsWith("/workspace"))
      return route.fulfill({
        json: { jobs: [], credentials: [], audit: [] },
      });
    if (
      pathname.endsWith("/dragon/radar") ||
      (pathname.endsWith("/overview") && searchParams.get("section") === "profiles")
    )
      return route.fulfill({
        status: 500,
        contentType: "text/plain",
        body: "Internal Server Error",
      });
    return route.fulfill({ json: [] });
  });
  for (const [path, endpoint] of [
    ["dragon/overview", "dragon"],
    ["hot-money/profiles", "overview"],
  ]) {
    await page.goto(url + "/#/" + path);
    await expect(page.getByText("GET /api/v1/" + endpoint + " · HTTP 500")).toBeVisible();
    await expect(page.locator("body")).not.toContainText(/Unexpected token|Internal Server/);
  }
});
