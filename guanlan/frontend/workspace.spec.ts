import { test, expect, type Page } from "@playwright/test";

/** 核对行情列顺序、股票代码位置和行内操作。 */
async function expectWatchlistLayout(page: Page) {
  await expect(page.getByRole("columnheader")).toHaveText([
    "", "股票", "评分", "最新价格", "涨幅", "成交量", "成交额", "量比", "换手",
    "总市值", "流通市值", "市盈率", "市净率", "营收", "净利润",
    "行业板块", "概念板块", "操作",
  ]);
  const row = page.getByRole("row").filter({ hasText: "腾讯控股" });
  const stock = row.getByRole("cell").nth(1);
  await expect(stock).toContainText("HK.00700");
  await expect(stock).toHaveCSS("white-space", "nowrap");
  await expect(row.getByRole("button", { name: /总览|同步数据/ })).toHaveCount(0);
}

test("个人登录与市场总览首页", async ({ page }) => {
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!password, "仅在已初始化的独立测试库运行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("市场参与动向", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "我的自选", exact: true }).first().click();
  await expect(page.getByRole("button", { name: /添加自选股/ })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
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
  await page.goto("http://127.0.0.1:8710/#/watchlist");
  await page.getByLabel("工作台密码").fill(process.env.GUANLAN_E2E_PASSWORD!);
  await page.keyboard.press("Enter");
  await expect(page.getByText("腾讯控股")).toBeVisible();
  await expectWatchlistLayout(page);
  await page.getByRole("button", { name: /同步最新行情/ }).click();
  const resp = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/plans/close/run"),
  );
  await page.getByText("计划任务", { exact: true }).click();
  await page
    .getByRole("row")
    .filter({ hasText: "收盘行情" })
    .getByText("立即执行")
    .click();
  const id = (await (await resp).json()).ids[0];
  await page.getByRole("link", { name: "任务中心" }).click();
  await expect(
    page
      .getByRole("row")
      .filter({
        has: page.getByRole("cell", { name: String(id), exact: true }),
      })
      .first(),
  ).toContainText("已完成", { timeout: 35000 });
  await page.getByText("我的自选", { exact: true }).first().click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("row")
    .filter({ hasText: "腾讯控股" })
    .getByRole("button", { name: /腾讯控股/ })
    .click();
  await expect(page.getByText(/最近 90 条收盘价/)).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});

test("工作台自选分组、个股总览与去范围计划任务回归", ({ page }) => workspaceScenario(page));
test("任务中心和历史日志按计划展开数据集", ({ page }) => workspaceScenario(page, true));

/** 复用同一套来源和任务模拟数据，日志回归独立于工作台菜单状态。 */
test("个股总览与研究抽屉回归", ({page})=>workspaceScenario(page,false,true));
async function workspaceScenario(page: Page, logsOnly = false, stockOnly=false) {
  const previewUrl = process.env.GUANLAN_PREVIEW_URL;
  test.skip(!previewUrl, "通过 GUANLAN_PREVIEW_URL 指向本地前端预览服务执行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  let loggedIn = false;
  let nextGroupId = 2;
  const groups: any[] = [
    {
      id: 1,
      name: "核心观察",
      sort_order: 0,
      count: 1,
      created_at: "2026-12-26T06:00:00Z",
    },
  ];
  let archivedStock: any;
  let purged = false;
  let configured = false;
  const watchlistItems: any[] = [
    {
      symbol: "HK.00700",
      market: "HK",
      name: "腾讯控股",
      note: "核心港股",
      added_at: "2026-12-26T06:00:00Z",
      group_ids: [1],
      latest_day: "2026-12-24",
      first_day: "2026-08-01",
      bars: 90,
      latest_close: 418.2,
      prev_close: 412.0,
      open: 413.0,
      high: 420.5,
      low: 411.2,
      change: 6.2,
      change_pct: 1.5,
      volume: 18500000,
      amount: 7650000000,
      turnover: 0.002,
      volume_ratio: 1.28, market_cap: 3100000000, float_cap: 2200000000,
      revenue: 550000000, net_income: -40000000, report_currency: "CNY",
      report_period: "2026-09-30", industries: ["互联网"], concepts: ["游戏", "云计算"],
      pe_ttm: 18.5,
      pb: 3.9,
      price_source: "snapshot",
      quote_at: "2026-12-26T06:55:00Z",
      currency: "HKD",
      provider: "tencent",
      checked_at: "2026-12-26T06:05:00Z",
      datasets: { 日线: 90, 龙虎榜: 1 },
    },
  ];
  const jobs: any[] = [
    {
      id: 101,
      kind: "collection",
      schedule_code: "prices",
      plan_codes: ["close"],
      trigger_type: "scheduled",
      created: "2026-12-26T06:00:00Z",
      finished_at: "2026-12-26T06:00:02Z",
      state: "partial",
      progress: 100,
      result: [
        { mode: "collection", symbol: "SH.600001", dataset: "日线", skipped: "covered", written: 0 },
        { mode: "collection", symbol: "HK.00700", dataset: "日线", error: "network_error", received: 0 },
        { mode: "collection", symbol: "SH.600519", dataset: "日线", error: "no_data", received: 0 },
        { mode: "collection", symbol: "HK.00700", dataset: "复权因子", error: "no_data", received: 0 },
        { mode: "collection", symbol: "HK.00700", dataset: "分钟", received: 5,
          attempts: [{ provider: "eastmoney", error: "no_data" }, { provider: "tencent" }] },
      ],
      error: null,
    },
  ];
  if (logsOnly) jobs.push({
    ...jobs[0], id: 99, schedule_code: null, plan_codes: ["base", "finance"],
    dataset_plans: { "股本": "base", "利润表": "finance" },
    result: [{dataset: "股本", symbol: "SH.600001"}, {dataset: "利润表", symbol: "SH.600001", error: "no_data"}],
  });
  if (logsOnly) {
    jobs[0].batch_id = 101;
    jobs.push(
      { ...jobs[0], id: 100, schedule_code: "boards", result: [{dataset: "同花顺行业日线",symbol: "SH"}] },
      { ...jobs[0], id: 98, batch_id: 98, result: [{dataset: "指数",symbol: "SH"}] },
    );
  }
  const schedules: any[] = [
    {
      code: "realtime",
      collection: {
        source: "tencent",
        datasets: ["行情快照"],
        markets: [],
        symbols: [],
        years: 1,
      },
      name: "实时与盘中",
      description: "独立高频实时快照，按日覆盖最新一条。",
      kind: "collection",
      network: true,
      enabled: false,
      schedule_type: "interval",
      schedule_config: { every: 15, unit: "minutes" },
      schedule_summary: "每 15 分钟",
      timezone: "Asia/Shanghai",
      next_run_at: null,
      last_run_at: null,
      updated_at: "2026-12-26T06:00:00Z",
      next_runs: ["2026-12-26T18:00:00+08:00"],
      active_job: null,
      latest_job: null,
    },
    {
      code: "prices",
      collection: {
        source: "tencent",
        datasets: ["日线"],
        markets: [],
        symbols: [],
        years: 3,
      },
      name: "行情与交易",
      description: "自动同步我的自选日线与行情。",
      kind: "collection",
      network: true,
      enabled: false,
      schedule_type: "daily",
      schedule_config: { time: "18:00", weekdays_only: false },
      schedule_summary: "每天 18:00",
      timezone: "Asia/Shanghai",
      next_run_at: null,
      last_run_at: null,
      updated_at: "2026-12-26T06:00:00Z",
      next_runs: [
        "2026-12-26T18:00:00+08:00",
        "2026-12-27T18:00:00+08:00",
        "2026-12-28T18:00:00+08:00",
      ],
      active_job: null,
      latest_job: null,
    },
    {
      code: "reference",
      collection: {
        source: "auto",
        datasets: ["证券", "历史成分", "日历"],
        markets: [],
        symbols: [],
        years: 1,
      },
      name: "基础与市场",
      description: "证券名录与交易日历。",
      kind: "collection",
      network: true,
      enabled: false,
      schedule_type: "daily",
      schedule_config: { time: "18:00", weekdays_only: false },
      schedule_summary: "每天 18:00",
      timezone: "Asia/Shanghai",
      next_run_at: null,
      last_run_at: null,
      updated_at: "2026-12-26T06:00:00Z",
      next_runs: ["2026-12-26T18:00:00+08:00"],
      active_job: null,
      latest_job: null,
    },
  ];
  schedules.push({ ...schedules[1], code: "flows", name: "资金与榜单",
    collection: { source: "auto", datasets: ["六类池"], markets: [], symbols: [], years: 1 } });
  const boards = { ...schedules[1], code: "boards", name: "板块与指数",
    collection: { source: "auto", datasets: ["同花顺行业日线"], markets: [], symbols: [], years: 1 } };
  schedules.push(boards);
  let nextJobId = 102;
  let workspaceReads = 0;
  let progressReads = 0;
  let historyReads = 0;
  let finishJob = false;
  const autoQuotes: string[][] = [];
  const records: string[] = [];
  let savedDocument = false;
  let scenario: any = null;
  let retryMetric = "";

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace("/api/v1/", "");

    if (path === "watchlist/composite") return route.fulfill({ json: [{symbol:"HK.00700",total:82,coverage:100,day:"2026-12-25"}] });
    if (path === "workbench/summary/recent") return route.fulfill({ json: { runs: [], plan: null } });
    if (path === "overview") return route.fulfill({ json: { day: "2026-01-05" } });
    if (path === "login" && req.method() === "POST") {
      loggedIn = true;
      return route.fulfill({ json: { ok: true } });
    }
    if (path === "logout" && req.method() === "POST") {
      loggedIn = false;
      return route.fulfill({ json: { ok: true } });
    }
    if (!loggedIn) {
      return route.fulfill({ status: 401, json: { detail: "login_required" } });
    }
    if (path === "watchlist/items/HK.00700" && req.method() === "DELETE") {
      archivedStock = watchlistItems.splice(watchlistItems.findIndex(i => i.symbol === "HK.00700"), 1)[0];
      return route.fulfill({ json: { ok: true } });
    }
    if (path === "watchlist/archived/SH.600000" && req.method() === "DELETE") {
      expect(url.searchParams.get("archived_at")).toBe("2026-12-27T01:00:00Z");
      purged = true;
      return route.fulfill({ json: { ok: true } });
    }
    if (path === "watchlist/archived") {
      return route.fulfill({ json: archivedStock ? [{
        ...archivedStock, archived_at: "2026-12-27T01:00:00Z", groups: ["核心观察"],
      }] : purged ? [] : [{
        symbol: "SH.600000", name: "浦发银行", groups: [], archived_at: "2026-12-27T01:00:00Z",
      }] });
    }
    if (path === "watchlist/refresh" && req.method() === "POST") {
      if (req.postData()) {
        const { symbols } = req.postDataJSON();
        autoQuotes.push(symbols);
        for (const item of watchlistItems) {
          if (symbols.includes(item.symbol)) item.latest_close = 1500;
        }
      }
      return route.fulfill({
        status: 202, json: { job_id: 994, reused: false },
      });
    }
    if (path === "jobs/994") {
      return route.fulfill({ json: { id: 994, state: "succeeded", progress: 100 } });
    }
    if (path === "watchlist" && req.method() === "GET") {
      const counts = new Map<number, number>();
      for (const item of watchlistItems) {
        for (const gid of item.group_ids) {
          counts.set(gid, (counts.get(gid) ?? 0) + 1);
        }
      }
      return route.fulfill({
        json: {
          groups: groups.map((g) => ({ ...g, count: counts.get(g.id) ?? 0 })),
          items: watchlistItems,
          markets: [...new Set(watchlistItems.map((i) => i.market))].sort(),
        },
      });
    }
    if (path === "market-coverage") {
      return route.fulfill({ json: { database: "test", bars: "0", end: "2026-12-24", markets: [] } });
    }
    if (path === "watchlist/groups" && req.method() === "POST") {
      const body = req.postDataJSON();
      const created = {
        id: nextGroupId++,
        name: body.name,
        sort_order: groups.length,
        count: 0,
        created_at: "2026-12-26T07:00:00Z",
      };
      groups.push(created);
      return route.fulfill({ status: 201, json: created });
    }
    if (path === "watchlist/items" && req.method() === "POST") {
      const body = req.postDataJSON();
      let added = 0;
      for (const sym of body.symbols as string[]) {
        if (archivedStock?.symbol === sym) {
          watchlistItems.unshift(archivedStock);
          archivedStock = null;
          added++;
          continue;
        }
        if (!watchlistItems.some((i) => i.symbol === sym)) {
          watchlistItems.unshift({
            symbol: sym,
            market: sym.split(".")[0],
            name: sym === "SH.600519" ? "贵州茅台" : "",
            note: body.note || "",
            added_at: "2026-12-26T07:05:00Z",
            group_ids: body.group_ids || [],
            latest_day: null,
            first_day: null,
            bars: 0,
            latest_close: null,
            prev_close: null,
            change_pct: null,
            currency: sym.startsWith("HK.") ? "HKD" : "CNY",
            provider: null,
            checked_at: null,
            datasets: {},
          });
          added++;
        }
      }
      return route.fulfill({ status: 201, json: { added, total: body.symbols.length } });
    }
    if (path.startsWith("scores/")) {
      if(path==="scores/rules") return route.fulfill({json:[{version:"v1",active:true,config:{}}]});
      return route.fulfill({json:{ruleVersion:"v1",tradeDate:"2026-12-24",items:[{
        stockCode:"HK.00700",stockName:"腾讯控股",tradeDate:"2026-12-24",ruleVersion:"v1",status:"ok",totalScore:82,baseScore:86,riskScore:4,
        rank:1,percentile:100,maScore:25,macdScore:20,volScore:15,rsiScore:11,kdjScore:7,bollScore:8,
        scoreChange1d:2,scoreChange5d:6,grade:"A",gradeName:"强势",trendLabel:"持续走强",
        scoreDetails:[{indicator:"ma",condition:"收盘 > MA5",matched:true,score:3,maxScore:3,values:{收盘:420}}],
        riskDetails:[{reason:"短期乖离",points:4,deduction:4,values:{乖离:0.1},note:""}]
      }]}})
    }
    if (path.startsWith("research/valuation/HK.00700")) {
      if (req.method()==="GET" && !path.endsWith("/7")) return route.fulfill({json:scenario?[{id:7,as_of:scenario.as_of,per_share:"8"}]:[]});
      const inputs=req.method()==="POST"?req.postDataJSON():scenario;
      const data={inputs,currency:"HKD",annuals:[{day:"2024-12-31",currency:"HKD",provider:"csv",standard:"HKFRS",values:{},sources:{}}],health:{dupont:{roe:0.24},tests:{"流动比率提高":null},risks:[],z_missing:[],f:null},pledges:[],market_day:"2025-01-01",comparison:{day:"2025-01-01",basis:"TTM",rows:[{symbol:"HK.00700",metrics:{pe:11}}],stats:{pe:{n:1,median:10,percentile:1}}}};
      if(!inputs.scenario)return route.fulfill({json:data});
      expect(inputs.scenario.wacc).toBe(0.1);
      scenario=inputs;
      const grid=[.09,.1,.11].map(wacc=>({wacc,cells:[-.01,0,.01].map(terminal=>({terminal,per_share:"8"}))}));
      return route.fulfill({json:{...data,id:7,dcf:{model:"fcff-fade-5-v1",wacc:.1,rows:[],grid,per_share:"8",enterprise:"1000",equity:"800",notes:[]}}});
    }
    if (path === "research/technicals/HK.00700") {
      const day = url.searchParams.get("as_of");
      return route.fulfill({json: {
        day, status:day==="2024-02-01"?"gap":"ok",samples:60,providers:["csv"],close:12,library:"0.6.8",pattern_count:61,
        standard:{RSI:{period:14,values:{real:73.5}}},domestic:{k:75,d:60,j:105,rsi6:66,bias6:1.2},
        periods:[{period:"周",strokes:{count:1,recent:[{start:"2024-01-01",end:"2024-01-22",first:10,last:12,confirmed:day}],candidate:{day,price:11,sign:-1,seen:day}},samples:23,day,confirmed:day,closing:12,signals:[{name:"20 周新高突破",level:11}]}],
        patterns:[{day,code:"DOUBLE_BOTTOM",name:"双底颈线突破",level:11,confirmed:true}],
        chips:{prices:[10,11,12,13],weights:[0.2,0.4,0.3,0.1],profit_ratio:day==="2026-12-23"?0.4:0.6,average_cost:11.3,cost_low:10,cost_high:13,cost_low70:10,cost_high70:12,concentration:0.13,concentration70:0.09,sample_days:60,algorithm:"cyq150-v1"}
      }});
    }
    if (path.startsWith("research/documents/HK.00700")) {
      const candidate = {token:"confirmed",provider:"cninfo",source_id:"123",published:"2025-01-01",metadata:{title:"示例年报",url:"https://static.cninfo.com.cn/123.pdf",dataset:"文件"}};
      if (req.method() === "POST") {
        expect(req.postDataJSON()).toEqual({token:"confirmed"});
        savedDocument=true;
        return route.fulfill({json:{id:1}});
      }
      if (req.method() === "DELETE") {
        savedDocument=false;
        return route.fulfill({json:{ok:true}});
      }
      if (path.endsWith("/search")) {
        expect(url.searchParams.get("q")).toBe("营收");
        return route.fulfill({json:{positive:[],risk:[{id:1,page_no:2,part:1,title:"示例年报",passage:"营收下降风险",citation:"[ID:1.2.1]",location:{line:5,section:"第二节 经营风险",unit:"万元",column:1,header:"项目",header_line:4,row:"营收"}}],match:[]}});
      }
      return route.fulfill({json:{candidates:[candidate],versions:savedDocument?[{...candidate,id:1,digest:"abc",enabled:true,pages:2,status:"ready",created_at:"2025-01-02"}]:[]}});
    }
    if (path === "research/fundamentals/HK.00700") {
      const missing = url.searchParams.has("report_period");
      return route.fulfill({json:{
        status:missing?"period_not_disclosed":"available",currency:"HKD",
        reports:{利润表:missing?[]:[{id:1,business_date:"2024-06-30",provider:"csv",body:{currency:"CNY",standard:"HKFRS",revenue:200},conversion:{method:"observed_mean",rate:"1.2",samples:2,amounts:{revenue:"240"}}}]},
        valuation:{pe:{value:"10",samples:20,percentile:55}},history:[],events:{}
      }});
    }
    const capitalData = {
            资金分档: [], 龙虎榜: [],
            大宗交易: Array.from({length:7},(_,i)=>({id:101+i,provider:"csv",business_date:"2026-12-"+(24-Math.max(0,i-1)),body:{amount:(7-i)*10000,shares:1000,price:12}})),
            南向持股: ["沪", "深"].map((channel, i) => ({
              id: i + 1, provider: "csv", business_date: "2026-12-24",
              body: { channel, holding: 10000000 + i, ratio: i ? 0 : 0.1234 },
            })),
          };
    if(path==="analysis/stocks/HK.00700/capital"){
      const key=url.searchParams.get("dataset") as keyof typeof capitalData;
      const until=url.searchParams.get("until")??"9999-12-31";
      const filtered=capitalData[key].filter(row=>row.business_date<=until);
      const dates=[...new Set(filtered.map(r=>r.business_date))].slice(0,Number(url.searchParams.get("days")));
      return route.fulfill({json:filtered.filter(r=>dates.includes(r.business_date))});
    }
    if (path.startsWith("analysis/stocks/")) {
      const sym = decodeURIComponent(path.slice("analysis/stocks/".length));
      const item = watchlistItems.find((i) => i.symbol === sym);
      if (!item) return route.fulfill({ status: 404, json: { detail: "not_in_watchlist" } });
      const bars =
        sym === "HK.00700"
          ? Array.from({ length: 120 }, (_, idx) => ({
              provider: "tencent",
              day: new Date(Date.UTC(2026, 11, 24 - idx)).toISOString().slice(0, 10),
              opening: 417 - idx * 0.4,
              high: 420 - idx * 0.4,
              low: 408 - idx * 0.4,
              closing: 418.2 - idx * 0.4,
              previous_close: 415.0,
              change: 3.2,
              change_pct: 0.0077,
              amplitude: 0.0289,
              volume: 18500000,
              amount: 7650000000 - (idx % 10) * 100000000,
              turnover: 0.002,
              fetched_at: "2026-12-26T06:05:00Z",
              currency: "HKD",
            }))
          : [];
      return route.fulfill({
        json: {
          heat: {popularity: {day:"2026-12-24",rank:7},theme_day:null,concepts:[]},
          item: {
            symbol: item.symbol,
            market: item.market,
            name: item.name,
            note: item.note,
            added_at: item.added_at,
            in_watchlist: true,
            group_ids: item.group_ids,
            groups: groups.filter((g) => item.group_ids.includes(g.id)).map((g) => ({ id: g.id, name: g.name })),
          },
          daily: {
            bars,
            summary: {
              first_day: bars.length ? bars[bars.length - 1].day : null,
              latest_day: bars.length ? bars[0].day : null,
              bars_count: bars.length,
              latest_close: bars.length ? bars[0].closing : null,
              prev_close: bars.length > 1 ? bars[1].closing : null,
              change_pct: bars.length > 1 ? 1.5 : null,
              high_90: bars.length ? 425 : null,
              low_90: bars.length ? 408 : null,
              currency: item.currency,
              providers: bars.length ? ["tencent"] : [],
              checked_at: item.checked_at,
            },
          },
          snapshot: {id:1,business_date:"2026-12-25",body:{last:"421.8",prev_close:"418.2",turnover:"0.006"}},
          valuation: [],
          flows:capitalData,
          reports: {
            利润表: ["2026-09-30","2026-06-30","2026-03-31","2025-12-31","2025-09-30","2025-06-30"].map((date, i) => ({
              id: i + 1, provider: "csv", business_date: date,
              body: { report_period: date, period: i === 3 ? "年报" : "季报", revenue: 230000000 - i * 10000000, net_income: 30000000 - i * 8000000 },
            })),
            指标: [{id:7,provider:"csv",business_date:"2025-12-31",body:{period:"年报",roe:0.1234,parent_profit:6000000,adjusted_profit:4500000,adjusted_profit_yoy:-0.125}}],
            资产负债表: [], 现金流量表: [], 财报头: [],
          },
          events: { 股东户数: [], 事件索引: [], 调研: [], 公司行动: [] },
          coverage: [
            { dataset: "日线", group_code: "prices", count: bars.length, latest_date: bars[0]?.day ?? null, provider: "tencent" },
            { dataset: "龙虎榜", group_code: "flows", count: 0, latest_date: null, provider: null },
          ],
        },
      });
    }
    if (path === "datasets") {
      return route.fulfill({
        json: {
          auto_routes: {
            日线: { HK: ["tencent"] },
            行情快照: { HK: ["tencent"] },
            同花顺行业日线: { SH: ["ths"] },
            证券: { SH: ["cninfo", "baostock"], SZ: ["cninfo", "baostock"] },
          },
          target_defaults: { ths_industry: ["半导体"] },
          target_kinds: { 同花顺行业日线: "ths_industry" },
          public: ["同花顺行业日线", "日历", "证券", "历史成分", "六类池", "龙虎榜"],
          names: {
            ifind: "同花顺 iFinD", tushare_pro: "Tushare Pro",
            akshare: "AKShare 公开数据",
            baostock: "BaoStock",
            eastmoney: "东方财富",
            tencent: "腾讯",
            csv: "本地 CSV",
            cninfo: "巨潮资讯",
            auto: "自动择源",
          },
          groups: {
            realtime: ["行情快照", "盘口档位"],
            prices: ["日线", "指数"],
            boards: ["同花顺行业日线"],
            flows: ["六类池"],
            reference: ["证券", "股本", "历史成分", "日历"],
          },
          online_groups: {
            realtime: ["行情快照"],
            prices: ["日线", "指数"],
            boards: ["同花顺行业日线"],
            flows: ["六类池"],
            reference: ["证券", "股本", "历史成分", "日历"],
          },
          tables: {
            日线: "daily_bar",
            行情快照: "quote_snapshot",
            证券: "security_master",
          },
          strategies: {
            日线: "watermark_7d",
            行情快照: "daily_latest",
            证券: "master_upsert",
          },
          options: {
            同花顺行业日线: { auto: ["SH"], ths: ["SH"] },
            日历: { auto: ["HK"], csv: ["HK"] },
            日线: { ifind: ["SH", "SZ"], tushare_pro: ["SH", "SZ"], auto: ["SH", "SZ", "BJ", "HK"], tencent: ["SH", "SZ", "BJ", "HK"], csv: ["SH", "HK"] },
            指数: { auto: ["SH", "SZ", "HK"], eastmoney: ["SH", "SZ", "HK"] },
            行情快照: { auto: ["SH", "SZ", "BJ", "HK"], tencent: ["SH", "SZ", "BJ", "HK"] },
            盘口档位: { csv: ["SH", "HK"] },
            证券: { auto: ["SH", "SZ", "BJ", "HK"], cninfo: ["SH", "SZ", "BJ", "HK"], csv: ["SH", "HK"] },
            六类池: { auto: ["SH", "SZ", "BJ"], eastmoney: ["SH", "SZ", "BJ"] },
            历史成分: { auto: ["SH", "SZ"], baostock: ["SH", "SZ"] },
            股本: { auto: ["SH", "SZ", "BJ"], eastmoney: ["SH", "SZ", "BJ"] },
          },
          fields: {
            日历: { calendar_date: ["自然日", "日期", "键必填"] },
            日线: { close: ["收盘", "价格", "必填"] },
            证券: { name: ["名称", "文本", "必填"] },
          },
        },
      });
    }
    if (decodeURIComponent(path) === "datasets/日历/coverage") {
      return route.fulfill({ json: {
        lower: "2026-01-01", upper: "2026-01-03", total: 1, failures: [],
        rows: [{ market: "HK", symbol: "", records: 0, first: null, last: null, sources: null,
          open_days: 0, closed_days: 0, unknown_days: 3, missing_ranges: [["2026-01-01", "2026-01-03"]] }],
      } });
    }
    if (decodeURIComponent(path) === "datasets/日线/coverage") {
      return route.fulfill({ json: {
        lower: "2026-01-01", upper: "2026-12-25", total: 1,
        rows: [{ market: "SH", symbol: "SH.600519", records: 0, first: null, last: null, sources: null }],
        failures: [{ provider: "eastmoney", count: 2 }],
        source_status: [
          { provider: "eastmoney", name: "东方财富", attempts: 3, failures: 2,
            latest: { finished_at: "2026-12-25T08:00:00Z", error: "rate_limited" },
            retry_at: "2026-12-25T08:10:00Z" },
          { provider: "tencent", name: "腾讯", attempts: 0, failures: 0, latest: null, retry_at: null },
        ],
        gaps: url.searchParams.get("symbol") === "SH.600519"
          ? { missing: ["2026-12-24"], unknown: 3, open_days: 1, can_repair: true }
          : null,
      } });
    }
    if (path === "limit-pools/2026-01-07/run" && req.method() === "POST") {
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      return route.fulfill({ status: 202, json: { id: 121 } });
    }
    if (path === "members/2026-01-06/run" && req.method() === "POST") {
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      return route.fulfill({ status: 202, json: { id: 120 } });
    }
    if (path === "market/SH.600519/repair/2026-12-24/run" && req.method() === "POST") {
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      return route.fulfill({ status: 202, json: { id: 119 } });
    }
    if (decodeURIComponent(path).startsWith("datasets/")) {
      records.push(decodeURIComponent(path));
      if (logsOnly && decodeURIComponent(path) === "datasets/日线") {
        expect(req.method()).toBe("GET");
        expect(url.searchParams.get("symbol")).toBe("");
        expect(url.searchParams.has("job_id")).toBe(false);
        expect(url.searchParams.has("lower") || url.searchParams.has("upper")).toBe(false);
        return route.fulfill({json: {configured: true, total: 2, rows: [11, 12].map(id => ({
          id, job_id: id, symbol: "SH.60000" + (id - 10), business_date: "2026-01-06",
          market: "SH", provider: "tencent", body: {close: id + 0.5},
        }))}});
      }
      return route.fulfill({ json: { total: 0, configured: true, rows: [] } });
    }
    if (path === "credentials") {
      configured = req.postDataJSON().name === "ifind" && req.postDataJSON().value === "mock-refresh";
      return route.fulfill({json:{ok:true}});
    }
    if (path === "research") {
      return route.fulfill({json: {options: {disabled: []},
        licensed: {ifind: {configured,can_save:true}, tushare_pro: {configured:true,can_save:true}},
        health: {ifind:{attempts:0,failed:0},tushare_pro:{attempts:0,failed:0},eastmoney: {attempts: 1, failed: 0}, baostock: {attempts: 0, failed: 0}}}});
    }
    if (logsOnly && path === "plans/close/diagnostics") {
      if (req.method() === "GET") return route.fulfill({json: {snapshot:{jobs:{prices:101}}}});
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      expect(url.searchParams.get("retry_job")).toBe("101");
      retryMetric = url.searchParams.get("retry_dataset") ?? "";
      return route.fulfill({json:{ids:[103]}});
    }
    if (path === "plans/close/logs") {
      return route.fulfill({ json: jobs.filter((job) => job.plan_codes?.includes("close")) });
    }
    if (path === "plans/live/logs") {
      historyReads++;
      return route.fulfill({ json: jobs.filter((job) => job.schedule_code === "realtime").map(job => ({
        ...job, plan_codes: ["live"], dataset_plans: { "实时行情": "live", "交易状态": "live" }
      })) });
    }
    if (/^jobs\/[0-9]+$/.test(path)) {
      const job = jobs.find((j) => j.id === Number(path.split("/")[1]));
      if (!job) return route.fulfill({ status: 404, json: { detail: "not_found" } });
      progressReads++;
      if (finishJob) {
        job.state = "succeeded";
        job.progress = 100;
        schedules.find((s) => s.code === job.schedule_code).active_job = null;
      }
      return route.fulfill({ json: { ...job, dataset_progress: [
        { dataset: "利润表", phase: null, total: 1, success: 0, failed: 1, skipped: 0, seconds: 1, issues: [] },
        { dataset: "实时行情", phase: null, unit: "批", total: 3, success: 1, skipped: 0,
          failed: 0, seconds: 2, current: "SH.600519", provider: "tencent",
          issues: [{ provider: "tencent", reason: "retry", count: 2 },
            { provider: "tencent", reason: "no_data", count: 2, details: [
              { symbol: "SH.600001", failed: true, start: "2026-01-05", end: "2026-01-08" },
              { symbol: "SH.600002", failed: false },
            ] }] },
        { dataset: "交易状态", phase: null, unit: "只", total: 100, success: 0,
          current: "SH.600001", step: "write", status_day: "2026-01-08", days_done: 14, days_total: 1211, batch_done: 32, batch_size: 4301, written: 448,
          skipped: 42, restored: 42, failed: 0, seconds: 0, issues: [] },
      ], progress: finishJob ? 100 : progressReads > 1 ? 68 : 35 } });
    }
    if (path === "workspace") {
      workspaceReads++;
      return route.fulfill({
        json: {
          watchlist_symbols: watchlistItems.map((i) => i.symbol),
          watchlist_markets: [...new Set(watchlistItems.map((i) => i.market))].sort(),
          jobs,
          schedules,
          credentials: ["tushare_pro"],
          audit: [{ at: "2026-12-26T06:00:00Z", action: "login" }],
        },
      });
    }
    if(path==="plans"){
      const plans=[
        ["base","基础数据",{reference:["证券","日历","历史成分"]}],
        ["close","收盘行情",{prices:["日线","指数"],boards:["同花顺行业日线"]}],
        ["capital","资金流向与市场情绪",{flows:["六类池"]}],
        ["live","实时行情",{realtime:["行情快照","盘口档位"]}]
      ].map(([code,name,owners])=>{
        const matching=schedules.filter(t=>Object.keys(owners).includes(t.code));
        return {code,name,owners,revision:0,enabled:false,managed:true,schedule_type:"daily",config:{time:"17:00"},summary:"每天 17:00",
          active:matching.filter(t=>t.active_job).map(t=>({...t.active_job,plan_code:code})),last:matching.find(t=>t.latest_job)?.latest_job}
      })
      return route.fulfill({json:plans})
    }
    if(path.startsWith("plans/")&&req.method()==="PUT"){
      for(const [code,part] of Object.entries(req.postDataJSON().parts??{})){
        const target=schedules.find(t=>t.code===code)
        if(target)target.collection=part
      }
      return route.fulfill({json:{ok:true}})
    }
    if (path === "schedules/estimate") return route.fulfill({json:Object.fromEntries(req.postDataJSON().datasets.map((ds:string)=>[ds,{stocks:ds==="行情快照"?2:0,covered:0,requests:2,added:2}]))});
    if (path === "schedules/preview" && req.method() === "POST") {
      const body = req.postDataJSON();
      const summary =
        body.schedule_type === "cron"
          ? `Cron · ${body.schedule_config.expression}`
          : body.schedule_type === "interval"
            ? `每 ${body.schedule_config.every} ${body.schedule_config.unit === "hours" ? "小时" : "分钟"}`
            : `${body.schedule_config.weekdays_only ? "工作日" : "每天"} ${body.schedule_config.time}`;
      return route.fulfill({
        json: {
          valid: true,
          schedule_type: body.schedule_type,
          schedule_config: body.schedule_config,
          schedule_summary: summary,
          next_runs: ["2026-12-28T18:05:00+08:00"],
        },
      });
    }
    if (path.startsWith("schedules/") && req.method() === "PATCH") {
      const code = path.slice("schedules/".length);
      const body = req.postDataJSON();
      const target = schedules.find((s) => s.code === code);
      if (target) {
        Object.assign(target, body);
        if (body.schedule_type === "cron") {
          target.schedule_summary = `Cron · ${body.schedule_config.expression}`;
        }
        target.next_run_at = target.enabled ? "2026-12-28T18:05:00+08:00" : null;
      }
      return route.fulfill({ json: target });
    }
    if (path.endsWith("/run") && req.method() === "POST") {
      const code = path==="plans/live/run"?"realtime":path.split("/")[1];
      const target = schedules.find((s) => s.code === code);
      const job = {
        id: nextJobId++,
        kind: "collection",
        schedule_code: code,
        trigger_type: "manual",
        created: "2026-12-26T07:10:00Z",
        finished_at: null,
        state: "running",
        progress: 35,
        result: [{ mode: "collection", symbol: "HK.00700", years: 3, written: 5 }],
        error: null,
      };
      jobs.unshift(job);
      if (target) {
        target.active_job = job;
        target.latest_job = job;
      }
      return route.fulfill({ status: 202, json: { id: job.id } });
    }
    if (path.endsWith("/stop") && req.method() === "POST") {
      const code = path.split("/")[1];
      const target = schedules.find((s) => s.code === code);
      if (target?.active_job) {
        target.active_job.state = "cancelled";
        target.active_job = null;
      }
      return route.fulfill({ json: { cancelled: [102] } });
    }
    if (path === "market") {
      records.push(path);
      return route.fulfill({
        json: {
          automatic: false,
          rows: [
            {
              provider: "tencent",
              symbol: "HK.00700",
              name: "腾讯控股",
              day: "2026-12-24",
              first_day: "2026-08-01",
              bars: 90,
              closing: 418.2,
              currency: "HKD",
              checked_at: "2026-12-26T06:05:00Z",
            },
          ],
        },
      });
    }
    return route.fulfill({ json: { ok: true } });
  });

  await page.addInitScript(() => localStorage.setItem(
    "guanlan:theme-settings:v1", JSON.stringify({primaryColor: "#7946bb", mode: "light"}),
  ));
  await page.goto(previewUrl!);
  await page.getByLabel("工作台密码").fill("test-password-123");
  await page.keyboard.press("Enter");

  if (logsOnly) {
    await expect(page.getByText("市场参与动向", { exact: true })).toBeVisible();
    await page.goto(previewUrl! + "/#/tasks");
    await expect(page.getByText("最近执行日志")).toBeVisible();
    await expect(page.getByText("收盘行情",{exact:true}).first()).toBeVisible();
    await expect(page.getByRole("button",{name:"日线",exact:true})).toHaveCount(0);
    await page.locator('tr[data-row-key="101"] .ant-table-row-expand-icon').click();
    for (const metric of ["日线", "复权因子", "分钟"]) {
      await expect(page.getByRole("cell", {name: metric, exact: true})).toHaveCount(1);
    }
    await page.getByRole("button", {name:"日线", exact:true}).click();
    const dailyData = page.getByRole("dialog", {name:"日线 · 全部本地数据"});
    await expect(dailyData.getByText("2 条", {exact:true})).toBeVisible();
    await expect(dailyData.getByText("SH.600001", {exact:true})).toBeVisible();
    await expect(dailyData.getByText("SH.600002", {exact:true})).toBeVisible();
    await dailyData.getByRole("button", {name:/关闭|Close/}).click();
    await expect(page.getByText("#101", {exact:true})).toHaveCount(1);
    await expect(page.getByText("#100", {exact:true})).toHaveCount(0);
    await expect(page.getByRole("cell", {name:"行业日线",exact:true})).toBeVisible();
    await expect(page.getByRole("cell", {name:"股本",exact:true})).toHaveCount(0);
    await page.locator('tr[data-row-key="99"] .ant-table-row-expand-icon').click();
    const capitalRow = page.getByRole("button",{name:"股本",exact:true}).locator("xpath=ancestor::tr[1]");
    await expect(capitalRow).toContainText("基础数据");
    await expect(capitalRow).not.toContainText("finance");
    await expect(page.getByRole("button",{name:"利润表",exact:true}).locator("xpath=ancestor::tr[1]")).not.toContainText("基础数据");

    await page.goto(previewUrl! + "/#/jobs");
    const pricesRow = page.locator('tr[data-row-key="close"]');
    await pricesRow.getByRole("button",{name:"历史日志"}).click();
    await expect(page.getByText("历史执行日志 · 收盘行情")).toBeVisible();
    const priceLogs = page.getByRole("dialog").filter({ hasText: "历史执行日志" });
    await expect(priceLogs.getByRole("button",{name:"日线",exact:true})).toHaveCount(0);
    await priceLogs.locator('tr[data-row-key="101"] .ant-table-row-expand-icon').click();
    await priceLogs.getByRole("button",{name:"日线",exact:true}).locator("xpath=ancestor::tr[1]").locator(".ant-table-row-expand-icon").click();
    await expect(priceLogs.getByText(/网络异常 × 1/)).toBeVisible();
    await expect(priceLogs.getByTitle("已有覆盖 1")).toBeVisible();
    await expect(priceLogs.getByRole("cell", {name:"行业日线",exact:true})).toBeVisible();
    const oldMetric = priceLogs.getByRole("cell", {name:"指数", exact:true});
    await expect(oldMetric).toHaveCount(0);
    const older = priceLogs.locator('tr[data-row-key="98"] .ant-table-row-expand-icon');
    await older.click();
    await expect(oldMetric).toBeVisible();
    await expect(priceLogs.getByRole("cell", {name:"日线",exact:true})).toBeVisible();
    await older.click();
    await expect(oldMetric).toBeHidden();

    await page.setViewportSize({width: 1800, height: 900});
    await expect.poll(async () => (await priceLogs.boundingBox())?.width).toBe(1600);
    await priceLogs.getByText("异常", {exact:true}).click();
    await expect(priceLogs.getByRole("cell",{name:"分钟",exact:true})).toHaveCount(0);
    await priceLogs.getByRole("button", {name:"复权因子", exact:true}).click();
    const emptyData = page.getByRole("dialog", {name:"复权因子 · 全部本地数据"});
    await expect(emptyData.getByText("当前条件没有已入库的记录")).toBeVisible();
    await emptyData.getByRole("button", {name:/关闭|Close/}).click();
    await expect(priceLogs.getByRole("radio", {name:"异常"})).toBeChecked();
    await priceLogs.getByRole("button",{name:"复权因子",exact:true}).locator("xpath=ancestor::tr[1]").getByRole("button", {name:"重试失败"}).click();
    await expect.poll(() => retryMetric).toBe("复权因子");
    await page.setViewportSize({width:390,height:844});
    await expect.poll(async () => (await priceLogs.boundingBox())?.width).toBe(390);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.setViewportSize({width: 1500, height: 900});
    await priceLogs.getByRole("button", {name:/关闭|Close/}).click();
    const rtRow = page.locator('tr[data-row-key="live"]');
    await rtRow.getByRole("button", { name: "立即执行" }).click();
    await expect(rtRow).toContainText("运行中");
    await rtRow.getByRole("button", { name: "历史日志" }).click();
    const history = page.getByRole("dialog").filter({ hasText: "历史执行日志" });
    await history.locator(".ant-table-row-expand-icon").first().click();
    await history.getByRole("button",{name:"实时行情",exact:true}).locator("xpath=ancestor::tr[1]").locator(".ant-table-row-expand-icon").click();
    await expect(history.getByRole("button",{name:"交易状态",exact:true}).locator("xpath=ancestor::tr[1]")).toContainText("42");
    await expect(history.getByText(/写入数据.*本批 32\/4301 只.*已写入 448 条/)).toBeVisible();
    await expect(history.getByText("14 / 1211 交易日")).toBeVisible();
    await expect(history.getByText(/请求重试 × 2/)).toBeVisible();
    await expect(history.getByText(/获取数据.*SH.600519/)).toBeVisible();
    await expect(history.getByText("1 / 3 批")).toBeVisible();

    await expect(history.getByText(/全市场行情|板块数据|指标进度|采集明细|利润表/)).toHaveCount(0);
    const historyStart = progressReads;
    await expect.poll(() => progressReads, { timeout: 8000 }).toBeGreaterThan(historyStart + 1);
    expect(historyReads).toBe(1);
    await page.keyboard.press("Escape");
    expect(errors).toEqual([]);
    return;
  }

  // 1. 从市场总览打开我的自选
  await expect(page.getByText("市场参与动向", { exact: true })).toBeVisible();
  await page.locator(".ant-menu-submenu-title").getByText("工作台",{exact:true}).click();
  await page.getByRole("link", { name: "我的自选", exact: true }).first().click();
  await expect(page.getByText("采集管理", { exact: true })).toBeVisible();
  await expect(page.getByText("数据中心", { exact: true })).toBeVisible();
  await expect(page.getByText("系统与安全", { exact: true })).toBeVisible();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  if(!stockOnly){

  await expectWatchlistLayout(page);
  const search = page.getByLabel("筛选自选股");
  await search.fill("不匹配的关键词");
  await expect(page.getByText("当前筛选条件下暂无股票")).toBeVisible();
  await page.getByRole("search", { name: "我的自选筛选" }).getByRole("button", { name: /重\s*置/ }).click();
  await expect(search).toHaveValue("");
  const quote = page.getByRole("row").filter({hasText: "腾讯控股"});
  await expect(quote.locator(".gl-stock-link")).toHaveCSS("color", "rgb(121, 70, 187)");
  await expect(quote.getByRole("cell").nth(1)).toHaveText("82.00");
  await expect(quote).not.toContainText("CNY");
  await expect(quote.getByRole("cell")).toContainText([
    "1.28", "31.00亿", "22.00亿", "18.50", "3.90", "5.50亿", "-4000.00万", "互联网", "游戏 +1",
  ]);
  await page.getByRole("button", { name: /同步最新行情/ }).click();

  await expect(page.getByText("自选股最新行情已同步")).toBeVisible();
  const remove = async () => {
    await page.getByRole("row").filter({ hasText: "腾讯控股" })
      .getByRole("button", { name: /归\s*档/ }).click();
    await page.getByRole("button", { name: "确认归档" }).click();
    await expect(page.getByRole("row").filter({ hasText: "腾讯控股" })).toHaveCount(0);
  };
  await remove();
  await page.getByRole("button", { name: /撤\s*销/ }).click();
  await expect(page.getByRole("row").filter({ hasText: "腾讯控股" })).toBeVisible();
  await remove();
  await page.getByRole("tab", { name: "已归档" }).click();
  await expect(page.getByText("核心港股")).toBeVisible();
  await page.getByRole("button", { name: "恢复自选" }).click();
  await expect(page.getByRole("row").filter({ hasText: "浦发银行" })).toBeVisible();
  const purgeButton = page.getByRole("button", { name: "彻底删除", exact: true });
  await purgeButton.click();
  await expect(page.getByText("此操作无法撤销")).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: /取\s*消/ }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(purged).toBe(false);
  await purgeButton.click();
  await page.getByRole("button", { name: "确认彻底删除" }).click();
  await expect(page.getByText("暂无已归档的股票")).toBeVisible();
  await page.getByRole("tab", { name: /全部 \(/ }).click();
  await expect(page.getByRole("row").filter({ hasText: "腾讯控股" })).toBeVisible();

  const group = page.getByRole("tab", { name: /核心观察 \(1\)/ });
  const more = page.getByRole("button", { name: "核心观察更多操作" });
  await page.mouse.move(0, 0);
  await expect(more.locator(".anticon")).toHaveCSS("opacity", "0");
  const beforeHover = await group.boundingBox();
  await group.hover();
  await expect(more.locator(".anticon")).toHaveCSS("opacity", "1");
  expect(await group.boundingBox()).toEqual(beforeHover);
  await group.click({ button: "right" });
  await page.getByRole("menuitem", { name: /删除分组/ }).click();
  const confirmGroup = page.getByRole("dialog");
  await expect(confirmGroup).toContainText("「核心观察」包含 1 只股票");
  await expect(confirmGroup.getByRole("button", { name: /取.*消/ })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(confirmGroup).toHaveCount(0);
  await more.focus();
  await more.press("Enter");
  await page.getByRole("menuitem", { name: /重命名/ }).click();
  await expect(page.getByLabel("自定义分组名称")).toHaveValue("核心观察");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.getByRole("tab", { name: /全部 \(/ }).click();
  // 2. 新建自定义分组并批量添加自选股
  await page.getByRole("button", { name: /新建分组/ }).click();
  await page.getByLabel("自定义分组名称").fill("高股息");
  await page.getByRole("button", { name: /保存分组/ }).click();
  await expect(page.getByRole("tab", { name: /高股息 \(0\)/ })).toBeVisible();

  await page.getByRole("button", { name: /添加自选股/ }).click();
  await page.getByLabel("自选股票代码").fill("SH.600519");
  await page.getByRole("button", { name: /加入自选并纳入采集/ }).click();
  await expect(page.getByText("贵州茅台")).toBeVisible();

  const rankedRows = page.locator("tbody tr[data-row-key]");
  await expect(rankedRows.first()).toContainText("82.00");

  expect(autoQuotes).toEqual([]);
  await page.getByRole("tab",{name:/未分组/}).click();
  await expect(rankedRows).toHaveCount(1);
  await expect(rankedRows.first()).toContainText("贵州茅台");
  await page.getByRole("tab",{name:/全部 \(/}).click();

  await page.locator(".ant-menu-submenu-title").getByText("数据中心",{exact:true}).click();
  await page.getByRole("link", { name: "数据浏览" }).click();
  await expect(page.getByRole("link", { name: "导出质量报告" })).toHaveAttribute("href", "/api/v1/research/quality.csv");
  await expect(page.getByRole("link", { name: "采集与证据" })).toHaveCount(0);
  await expect(page.getByText("选择数据集后查看本地记录")).toBeVisible();
  expect(records).toEqual([]);
  await page.locator(".ant-select[aria-label='浏览数据集']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^日线$/ }).click();
  await expect(page.getByText("当前条件没有已入库的记录")).toBeVisible();
  expect(records).toEqual(["datasets/日线"]);
  await page.getByRole("button", { name: "数据覆盖" }).click();
  const coverage = page.getByRole("dialog").filter({ hasText: "日线 · 数据覆盖" });
  await expect(coverage).toContainText("eastmoney · 2 次");
  await expect(coverage).toContainText("尝试 3 次，失败 2 次");
  await expect(coverage).toContainText("冷却至");
  await expect(coverage).toContainText("暂无尝试记录");
  await coverage.getByText("查看缺口").click();
  await expect(coverage).toContainText("缺少日历依据 3 天");
  await coverage.getByRole("button", { name: /补\s*采/ }).click();
  await page.getByText("确认补采", { exact: true }).click();
  await expect(coverage).toContainText("补采任务 #119 已提交");
  await expect(coverage.getByRole("button", { name: "刷新覆盖" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(coverage).toBeHidden();
  await page.locator(".ant-select[aria-label='采集计划']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^基础数据$/ }).click();
  await page.locator(".ant-select[aria-label='浏览数据集']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^日历$/ }).click();
  await page.getByRole("button", { name: "数据覆盖" }).click();
  const calendar = page.getByRole("dialog").filter({ hasText: "日历 · 数据覆盖" });
  const toggle = calendar.getByLabel("HK 日历缺口");
  await expect(toggle).toContainText("未知 3 天 · 1 段");
  await toggle.press("Enter");
  await expect(calendar.getByRole("listitem").filter({ hasText: "2026-01-01 至 2026-01-03" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(calendar).toBeHidden();
  await page.locator(".ant-select[aria-label='浏览数据集']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^证券$/ }).click();
  const onDate = page.getByLabel("生效查询日");
  const effectiveRequest = page.waitForRequest(r => r.url().includes("effective_on=2026-01-05"));
  await onDate.fill("2026-01-05");
  await onDate.press("Enter");
  await effectiveRequest;
  await expect(page.getByText(/2026-01-05 有效记录/)).toBeVisible();
  await expect(page.getByRole("button", {name: "数据覆盖"})).toBeDisabled();
  await page.locator(".ant-select[aria-label='浏览数据集']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^历史成分$/ }).click();
  await onDate.fill("2026-01-06");
  await onDate.press("Enter");
  await page.getByRole("button", { name: "补采当日成分" }).click();
  await page.getByText("确认补采", { exact: true }).click();
  await expect(page.getByText(/成分任务 #120 已提交/)).toBeVisible();
  await page.locator(".ant-select[aria-label='采集计划']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^资金流向与市场情绪$/ }).click();
  await page.locator(".ant-select[aria-label='浏览数据集']").click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^六类池$/ }).click();
  const poolDate = page.getByLabel("榜单日期");
  const poolRead = page.waitForRequest(r => r.url().includes("lower=2026-01-07&upper=2026-01-07"));
  await poolDate.fill("2026-01-07");
  await poolDate.press("Enter");
  await poolRead;
  await page.getByRole("button", { name: "补采当日六类池" }).click();
  await page.getByText("确认补采", { exact: true }).click();
  await expect(page.getByText(/六类池任务 #121 已提交/)).toBeVisible();
  if(!await page.getByRole("link",{name:"我的自选"}).isVisible())await page.locator(".ant-menu-submenu-title").getByText("工作台",{exact:true}).click();
  await page.getByRole("link", { name: "我的自选" }).click();
  }

  // 3. 点开自选股进入个股综合总览页签
  await page
    .getByRole("row")
    .filter({ hasText: "腾讯控股" })
    .getByRole("button", { name: /腾讯控股/ })
    .click();
  await expect(page.getByRole("tab", { name: /HK\.00700 · 腾讯控股/ })).toBeVisible();
  await expect(page.getByText("本地数据覆盖情况")).toBeVisible();
  const study = page.locator(".stock-study:visible").first();
  const inspect = async (name:string) => {
    await study.getByRole("button",{name,exact:true}).click();
    await expect(page.getByRole("dialog",{name,exact:true})).toBeVisible();
  };
  const dismiss = async () => {
    await page.getByRole("dialog").locator(".ant-drawer-close").click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  };
  await expect(study.getByRole("tab")).toHaveText(["总览","资金流向","财务估值","资讯公告"]);
  const research = study.getByRole("complementary",{name:"研究摘要"});
  await expect(research).toContainText("综合评分 82.00");
  await expect(research).toContainText("人气第 7 名");
  await study.getByLabel("技术副图").selectOption("MACD");
  for (const name of ["个股游资","量化信号","市场情绪","AI投研","综合评分"]) {
    await inspect(name);
    await dismiss();
  }
  for (const [dimension,title] of [["资金","资金流向"],["基本面","基本面"],["估值","估值"]]) {
    await study.locator(".stock-bars button").filter({hasText:dimension}).click();
    await expect(page.getByRole("dialog",{name:title,exact:true})).toBeVisible();
    await dismiss();
  }
  await expect(study.getByLabel("技术副图")).toHaveValue("MACD");
  await study.getByLabel("技术副图").selectOption("全部副图");
  await inspect("技术指标");
  await expect(page.getByText("技术指标综合评分", {exact:true})).toBeVisible();
  await expect(page.locator(".gl-technical-score")).toContainText("82.00");
  await page.getByRole("button",{name:"明细与排名"}).click();
  const scoring=page.getByRole("dialog").last();
  await expect(scoring).toContainText("短期乖离");
  await expect(scoring).toContainText("收盘 > MA5");
  await scoring.getByRole("tab",{name:"历史趋势"}).click();
  await expect(scoring.locator(".gl-score-history")).toBeVisible();
  await scoring.getByRole("tab",{name:"自选排名"}).click();
  await expect(scoring.getByText("腾讯控股 HK.00700")).toBeVisible();
  await scoring.locator(".ant-drawer-close").click();
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await dismiss();
  await expect(page.getByText(/最近 90 期/)).toBeVisible();
  const indicators = page.locator(".gl-indicators");
  const chart = page.locator(".gl-quotes");
  for (const name of ["KDJ", "RSI14", "MACD"]) {
    await expect(chart.locator(`g[aria-label="${name}走势"]`)).toBeVisible();
    await expect(indicators).toContainText(name);
  }
  await expect(indicators).toContainText("MA60");
  await expect(indicators.locator("svg")).toHaveCount(0);
  await expect(page.locator(".gl-readings")).toContainText("76.50亿");
  await expect(research.getByRole("button",{name:"筹码分布"})).toHaveCount(0);
  await expect(study.locator(".gl-direction").first()).toHaveAttribute("aria-label","看涨");
  await expect(page.locator(".stock-change")).toContainText("+0.86%");
  await chart.press("ArrowLeft");
  await inspect("技术指标");
  await expect(page.getByLabel("日 K 截止日")).toHaveValue("2026-12-23");
  await expect(page.getByRole("dialog")).toContainText("40.00%");
  await dismiss();
  await expect(indicators).toHaveAccessibleName(/日K · 2026-12-23/);
  await expect(page.locator(".gl-readings")).toContainText("75.50亿");
  await chart.press("ArrowRight");
  await expect(indicators).toHaveAccessibleName(/日K · 2026-12-24/);
  await expect(page.getByText(/数据日期 2026-12-25 · 快照/)).toBeVisible();
  await expect(page.locator(".gl-price strong")).toHaveText("421.800");
  const heat = page.getByRole("button", { name: "查看个股人气与概念日线" });
  await expect(heat).toContainText("第 7 名");
  await heat.click();
  await expect(page.getByRole("dialog")).toContainText("港股人气榜");
  await page.getByRole("dialog").locator(".ant-modal-close").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const panel = page.locator(".gl-stock-focus");
  await panel.scrollIntoViewIfNeeded();
  await expect(panel).toBeInViewport();
  expect(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
  await page.getByRole("tab",{name:"财务估值"}).click();
  await expect(page.getByText("营业收入（元）", { exact: true })).toBeVisible();
  await expect(page.locator(".gl-fact").first()).toContainText("2.30亿");
  expect(await page.locator(".gl-finance .gl-fact").evaluateAll(cards =>
    cards.every(c => c.scrollWidth <= c.clientWidth && c.scrollHeight <= c.clientHeight)
  )).toBe(true);
  await page.getByRole("button", { name: "年度", exact: true }).click();
  await expect(page.locator(".gl-finance .gl-fact").first().locator("b")).toHaveText("2.00亿");
  const financialCharts = page.locator(".gl-finance:visible .gl-fact");
  await expect(financialCharts.filter({ hasText: "扣非归母净利润（元）" })).toContainText("450.00万");
  await expect(financialCharts.filter({ hasText: "归母与扣非差额" })).toContainText("150.00万");
  await expect(financialCharts.filter({ hasText: "扣非归母净利润同比" })).toContainText("-12.50%");
  await page.getByRole("button", { name: "盈利能力" }).click();
  await expect(page.locator(".gl-finance:visible")).toContainText("12.34%");
  await page.getByRole("button", { name: "历史基本面" }).click();
  await expect(page.getByText(/期间实收日均汇率/)).toBeVisible();
  await expect(page.getByText(/PE 10 · 分位 55%/)).toBeVisible();
  await page.getByLabel("报告期（可选）").fill("2024-03-31");
  await expect(page.getByText(/本地未见该期披露/)).toBeVisible();
  await study.getByRole("button",{name:"财务",exact:true}).click();
  await page.getByRole("button", { name: "季度", exact: true }).click();
  await page.getByRole("button", { name: "经营业绩" }).click();
  await study.getByRole("tab",{name:"总览",exact:true}).click();
  for (const period of ["周K", "月K", "分时", "日K"]) {
    await page.getByText(period, { exact: true }).click();
    if (period === "周K") await expect(page.locator(".gl-readings")).toContainText("300.00亿");
    if (period === "月K") await expect(page.locator(".gl-readings")).toContainText("1740.00亿");
    if (period === "分时")
      await expect(page.getByText(/暂无本地分时/)).toBeVisible();
    else
      await expect(page.getByRole("img", { name: period + "价格与成交量" })).toBeVisible();
  }
  await expect(page.getByRole("tab", { name: /行情明细|板块行业/ })).toHaveCount(0);

  await page.getByRole("tab",{name:"财务估值"}).click();
  await page.getByRole("button", { name: "财务体检与估值" }).click();
  await expect(page.getByText(/杜邦分解.*24.00%/)).toBeVisible();
  await page.getByRole("button", { name:"同行对比" }).click();
  await expect(page.getByText(/目标分位 100.00%/)).toBeVisible();
  await page.getByRole("button", { name:"DCF 估值" }).click();
  for (const [name,v] of [["基期 FCFF","100"],["总股本（股）","100"],["净债务","150"],["少数股东权益","50"],["首年增长率 (%)","0"],["永续增长率 (%)","0"],["WACC (%)","10"]]) {
    await page.getByRole("spinbutton",{name}).fill(v, {timeout: 8000});
  }
  await page.getByRole("button",{name:"计算并保存情景"}).click();
  await expect(page.getByText(/估值快照 #7/)).toBeVisible();
  await expect(page.getByText(/每股估算敏感性/)).toBeVisible();
  await study.getByRole("tab",{name:"总览",exact:true}).click();
  await inspect("技术指标");
  await expect(page.getByRole("img",{name:/筹码价格分布/})).toBeVisible();
  await page.getByLabel("查看筹码价档").press("End");
  await expect(page.getByText(/价格 13.000 · 占比 10.00%/)).toBeVisible();
  await expect(page.getByText(/20 周新高突破/)).toBeVisible();
  await page.getByText(/周线 · 已确认 1 笔/).click();
  await expect(page.getByText(/候选底分型/)).toBeVisible();
  await expect(page.getByText(/双底颈线突破/)).toBeVisible();
  await page.getByLabel("日 K 截止日").fill("2024-02-01");
  await expect(page.getByText(/开市日行情缺失/)).toBeVisible();
  await dismiss();
  await page.getByRole("tab",{name:"资讯公告"}).click();
  await page.getByRole("button", { name: "原文库" }).click();
  await page.getByRole("button", { name: /候选原文/ }).click();
  await page.getByRole("button", { name: "采集 PDF" }).click();
  await page.getByRole("button", { name: "授权并采集" }).click();
  await page.getByRole("button", { name: "已入库（1）" }).click();
  await page.getByLabel("原文关键词").fill("营收");
  await page.getByLabel("原文关键词").press("Enter");
  await expect(page.getByText("营收下降风险")).toBeVisible();
  await expect(page.getByText(/表头第 4 行 · 第 1 列/)).toBeVisible();
  await expect(page.getByText("[ID:1.2.1]")).toBeVisible();
  await page.getByRole("button", { name: /撤\s*权/ }).click();
  await page.getByRole("button", { name: "撤销并删除" }).click();
  await expect(page.getByRole("button", { name: "已入库（0）" })).toBeVisible();
  await expect(page.getByText("营收下降风险")).toHaveCount(0);
  await page.getByRole("tab", { name: "资金流向", exact: true }).click();
  const capital = page.locator(".gl-capital .gl-fact");
  await expect(capital).toHaveCount(4);
  await expect(capital.filter({ hasText: "南向持股占比 · 沪" })).toContainText("12.34%");
  await expect(capital.filter({ hasText: "南向持股占比 · 深" })).toContainText("0.00%");

  await study.getByRole("button",{name:"大宗交易",exact:true}).click();
  await expect(capital).toHaveCount(3);
  await expect(study.locator(".stock-controls")).toContainText("6 条");
  await study.getByRole("button",{name:"近 10 日"}).click();
  await expect(study.locator(".stock-controls")).toContainText("7 条");
  await study.getByLabel("资金截止日").fill("2026-12-21");
  await study.getByLabel("资金截止日").press("Enter");
  await expect(study.locator(".stock-controls")).toContainText("3 条");
  await expect(study.locator(".ant-table-tbody tr[data-row-key]")).toHaveCount(3);

  // 4. 切换到计划任务：确认独立「实时与盘中」组存在、去掉了市场与股票范围输入、无联网源标明「暂不支持联网」
  if(stockOnly){expect(errors).toEqual([]);return}
  await page.locator(".ant-menu-submenu-title").getByText("采集管理",{exact:true}).click();
  await page.getByRole("link", { name: "任务中心" }).click();
  await page.getByRole("link", { name: "计划任务" }).click();
  await expect(page.getByText("最近执行日志")).toHaveCount(0);
  await expect(page.getByText("计划调度管理",{exact:true})).toBeVisible();
  await expect(page.getByText("全市场日线覆盖")).toHaveCount(0);
  await expect(page.getByText("已注册计划任务")).toHaveCount(0);
  await page.getByRole("button", { name: "来源管理" }).click();
  const manager = page.getByRole("dialog", {name:"来源管理"});
  await manager.getByRole("button", {name:"配置凭据"}).click();
  await page.getByLabel("refresh_token").fill("mock-refresh");
  await page.getByRole("button", {name:"加密保存"}).click();
  await expect(manager.getByText("已配置", {exact:true})).toHaveCount(2);
  await manager.getByLabel("搜索来源").fill("证券宝");
  await expect(manager.getByText("Tushare Pro")).toHaveCount(0);
  await manager.getByLabel("搜索来源").clear();
  await expect(page.getByRole("dialog").getByText("东方财富", { exact: true })).toBeVisible();
  await expect(page.getByRole("dialog").getByText("eastmoney")).toBeVisible();
  await expect(page.getByRole("dialog").getByText("证券宝", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  const pricesRow=page.locator('tr[data-row-key="close"]');
  await pricesRow.getByRole("button",{name:/配\s*置/}).click();
  await page.locator(".ant-select[aria-label='日线来源']").click();
  await page.locator(".ant-select-item-option").filter({hasText:"同花顺 iFinD"}).click();
  await expect(page.getByText("授权平台按接口检查权限和额度")).toBeVisible();
  await page.keyboard.press("Escape");
  await pricesRow.getByRole("button",{name:/配\s*置/}).click();
  await page.getByRole("button",{name:/选择行业 · 已选/}).click();
  await page.getByLabel("搜索行业").fill("银行");
  await page.getByLabel("搜索行业").press("Enter");
  await page.getByRole("button",{name:"确定（2/20）"}).click();
  await page.getByRole("button",{name:/保存配置/}).click();
  await expect.poll(()=>boards.collection.targets).toEqual({ths_industry:["半导体","银行"]});
  const publicRow=page.locator('tr[data-row-key="base"]');
  await publicRow.getByRole("button",{name:/配\s*置/}).click();
  await expect(page.getByText("公共数据 · 全量",{exact:true}).first()).toBeVisible();
  await page.getByText("预览采集范围").click();
  await expect(page.getByText(/证券 · SH 巨潮资讯 → BaoStock/)).toBeVisible();
  await expect(page.getByText(/证券 · 0 股/)).toBeVisible();
  await page.keyboard.press("Escape");
  const rtRow=page.locator('tr[data-row-key="live"]');
  await rtRow.getByRole("button", { name: "立即执行" }).click();
  await expect(rtRow).toContainText("运行中");
  const beforePoll = workspaceReads;
  await rtRow.getByRole("button", { name: /配\s*置/ }).click();
  await expect(rtRow.locator('[role="progressbar"]')).toHaveAttribute("aria-valuenow", "68", { timeout: 10000 });
  expect(workspaceReads).toBe(beforePoll);
  await expect(page.locator(".ant-table-wrapper .ant-spin-spinning")).toHaveCount(0);
  await expect(page.getByPlaceholder("查找数据集")).toBeVisible();
  await page.keyboard.press("Escape");
  await rtRow.getByRole("button", { name: /配\s*置/ }).click();
  finishJob = true;
  await expect(rtRow).toContainText("已完成", { timeout: 10000 });
  await expect(page.getByPlaceholder("查找数据集")).toBeVisible();
  await expect(page.getByLabel("采集市场")).toHaveCount(0);
  await expect(page.getByLabel("证券范围")).toHaveCount(0);
  await expect(page.getByLabel("网络异常重试").first()).toBeVisible();
  await expect(page.getByLabel("重试前等待").first()).toBeVisible();
  await expect(page.getByRole("checkbox",{name:"盘口档位"})).toBeDisabled();
  await expect(page.getByText("暂不支持联网",{exact:true})).toBeVisible();
  await page.getByText("预览采集范围").click();
  await expect(page.getByText(/行情快照 · 2 股/)).toBeVisible();
  await page.getByRole("button",{name:/保存配置/}).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // 5. 窄屏无横向溢出且可正常退出
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByText("退出登录").click();
  await expect(page.getByLabel("工作台密码")).toBeVisible();
  expect(errors).toEqual([]);
}
