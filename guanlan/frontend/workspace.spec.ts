import { test, expect } from "@playwright/test";

test("个人登录与行情首页", async ({ page }) => {
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!password, "仅在已初始化的独立测试库运行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("combobox", { name:"浏览数据集" })).toBeVisible();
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
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(process.env.GUANLAN_E2E_PASSWORD!);
  await page.keyboard.press("Enter");
  await page.getByText("数据浏览", { exact: true }).first().click();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  const resp = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/schedules/prices/run"),
  );
  await page.getByText("计划任务", {exact:true}).click();
  await page.getByRole("row").filter({hasText:"行情与交易"}).getByText("立即执行").click();
  const id = (await (await resp).json()).id;
  await expect(
    page
      .getByRole("row")
      .filter({
        has: page.getByRole("cell", { name: String(id), exact: true }),
      })
      .first(),
  ).toContainText("已完成", { timeout: 35000 });
  await page.getByText("数据浏览", { exact: true }).first().click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("row")
    .filter({ hasText: "腾讯控股" })
    .getByText("查看日线")
    .click();
  await expect(page.getByText(/最近 90 条收盘价/)).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});

test("ProComponents 标准 Admin 布局、多页签关闭与多主题配置", async ({ page }) => {
  const previewUrl = process.env.GUANLAN_PREVIEW_URL;
  test.skip(!previewUrl, "通过 GUANLAN_PREVIEW_URL 指向本地前端预览服务执行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  let loggedIn = false;
  const pools = [
    {
      id: 1,
      name: "核心观察",
      mode: "deep",
      symbols: ["SH.600519", "HK.00700"],
    },
  ];
  const jobs: any[] = [
    {
      id: 101,
      kind: "preview",
      schedule_code: "prices",
      trigger_type: "scheduled",
      created: "2026-12-26T06:00:00Z",
      finished_at: "2026-12-26T06:00:02Z",
      state: "succeeded",
      progress: 100,
      result: [{ mode: "deep", symbol: "HK.00700", years: 10 }],
      error: null,
    },
  ];
  const schedules: any[] = [
    {
      code: "prices",
      collection:{source:"tencent",datasets:["日线"],markets:["HK","SH"],symbols:["HK.00700","SH.600519"],years:3},
      name: "行情与交易",
      description: "联网拉取已授权清单日线。",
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
  ];
  schedules.push({...schedules[0],code:"reference",kind:"collection",name:"基础与市场",
    description:"按组采集",collection:{source:"csv",datasets:["日历"],markets:["SH"],symbols:[],years:2}});
  let nextJobId = 102;

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace("/api/v1/", "");

    if (path === "login" && req.method() === "POST") {
      loggedIn = true;
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
    }
    if (path === "logout" && req.method() === "POST") {
      loggedIn = false;
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
    }
    if (!loggedIn) {
      return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "login_required" }) });
    }
    if (path === "datasets") return route.fulfill({json:{
      public:["日历","证券"],names:{tencent:"腾讯",csv:"本地 CSV",cninfo:"巨潮资讯",auto:"自动择源"},groups:{prices:["日线"],reference:["日历","证券"]},
      options:{日线:{tencent:["SH","HK"]},日历:{csv:["SH"]},证券:{csv:["SH"],cninfo:["SH"],auto:["SH"]}},
      fields:{日历:{calendar_date:["自然日","日期","键必填"],is_open:["开市","布尔","按适用性"]}},verified:["tencent:日线:HK","tencent:日线:SH"],
    }});
    if (decodeURIComponent(path) === "datasets/日线") return route.fulfill({json:{total:0,configured:true,rows:[]}});
    if (decodeURIComponent(path) === "datasets/日历") return route.fulfill({json:{
      total:1,configured:true,rows:[{id:1,market:"SH",symbol:"",business_date:"2026-12-25",provider:"csv",revision:2,
        fetched_at:"2026-12-26T08:00:00Z",job_id:92,body:{calendar_date:"2026-12-25",is_open:true}}],
    }});
    if (path === "workspace") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          pools,
          jobs,
          schedules,
          credentials: ["tushare_pro"],
          audit: [{ at: "2026-12-26T06:00:00Z", action: "login" }],
        }),
      });
    }
    if (path === "schedules/preview" && req.method() === "POST") {
      const body = req.postDataJSON();
      const summary =
        body.schedule_type === "cron"
          ? `Cron · ${body.schedule_config.expression}`
          : body.schedule_type === "interval"
            ? `每 ${body.schedule_config.every} ${body.schedule_config.unit === "hours" ? "小时" : "分钟"}`
            : `${body.schedule_config.weekdays_only ? "工作日" : "每天"} ${body.schedule_config.time}`;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          valid: true,
          schedule_type: body.schedule_type,
          schedule_config: body.schedule_config,
          schedule_summary: summary,
          next_runs: [
            "2026-12-28T18:05:00+08:00",
            "2026-12-29T18:05:00+08:00",
            "2026-12-30T18:05:00+08:00",
          ],
        }),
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
        } else if (body.schedule_type === "interval") {
          target.schedule_summary = `每 ${body.schedule_config.every} ${body.schedule_config.unit === "hours" ? "小时" : "分钟"}`;
        } else if (body.schedule_type === "daily") {
          target.schedule_summary = `${body.schedule_config.weekdays_only ? "工作日" : "每天"} ${body.schedule_config.time}`;
        }
        target.next_run_at = target.enabled ? "2026-12-28T18:05:00+08:00" : null;
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(target) });
    }
    if (path.endsWith("/run") && req.method() === "POST") {
      const code = path.split("/")[1];
      const target = schedules.find((s) => s.code === code);
      const job = {
        id: nextJobId++,
        kind: target?.kind ?? "daily",
        schedule_code: code,
        trigger_type: "manual",
        created: "2026-12-26T07:10:00Z",
        finished_at: null,
        state: "running",
        progress: 35,
        result: [{ mode: "deep", symbol: "HK.00700", years: 10, written: 5 }],
        error: null,
      };
      jobs.unshift(job);
      if (target) {
        target.active_job = job;
        target.latest_job = job;
      }
      return route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ id: job.id }) });
    }
    if (path.endsWith("/stop") && req.method() === "POST") {
      const code = path.split("/")[1];
      const target = schedules.find((s) => s.code === code);
      if (target?.active_job) {
        target.active_job.state = "cancelled";
        target.active_job.finished_at = "2026-12-26T07:10:15Z";
        target.active_job = null;
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ cancelled: [102] }) });
    }
    if (path.endsWith("/logs") && req.method() === "GET") {
      const code = path.split("/")[1];
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(jobs.filter((j) => j.schedule_code === code)),
      });
    }
    if (path === "market") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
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
        }),
      });
    }
    if (path === "market/HK.00700") {
      const bars = Array.from({ length: 90 }, (_, idx) => ({
        provider: "tencent",
        day: `2026-09-${String((idx % 28) + 1).padStart(2, "0")}-${idx}`,
        opening: 400 + idx * 0.2,
        high: 405 + idx * 0.2,
        low: 398 + idx * 0.2,
        closing: 402 + idx * 0.2,
        fetched_at: "2026-12-26T06:05:00Z",
        currency: "HKD",
      }));
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(bars) });
    }
    if (path === "jobs" && req.method() === "POST") {
      return route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ id: 101 }) });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
  });

  await page.addInitScript(() => {
    if (!localStorage.getItem("guanlan:open-tabs:v1")) {
      localStorage.setItem("guanlan:open-tabs:v1", JSON.stringify([{ key: "/pools", kind: "static", title: "股票清单" }]));
    }
  });
  await page.goto(previewUrl! + "#/pools");
  await page.getByLabel("工作台密码").fill("test-password-123");
  await page.keyboard.press("Enter");
  await expect(page.getByText("股票清单", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "字段字典" }).click();
  await page.getByLabel("检索字段").fill("exit_cash");
  await expect(page.getByText("退市现金对价")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("combobox", { name:"浏览数据集" })).toBeVisible();

  // 验证左侧三大分组默认展开可见，并依次通过子菜单打开多个业务 Tab
  await expect(page.getByText("采集管理", { exact: true })).toBeVisible();
  await expect(page.getByText("数据中心", { exact: true })).toBeVisible();
  await expect(page.getByText("系统与安全", { exact: true })).toBeVisible();

  await page.getByText("数据浏览", { exact: true }).first().click();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  await page.getByText("计划任务", { exact: true }).click();
  await expect(page.getByText("采集范围预览",{exact:true})).toHaveCount(0);
  await expect(page.getByText("行情与交易").first()).toBeVisible();

  const reference=page.getByRole("row").filter({hasText:"基础与市场"}).first();
  await reference.getByRole("button",{name:/配置/}).click();
  await expect(page.getByText(/读取服务端 inbox/)).toBeVisible();
  await page.getByRole("button",{name:/保存配置/}).click();
  await page.getByText("数据浏览",{exact:true}).first().click();
  await page.locator(".ant-select[aria-label=任务分组]").click();
  await page.locator(".ant-select-item-option").filter({hasText:"基础与市场"}).click();
  await expect(page.getByText("2026-12-25",{exact:true}).first()).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByText("导出本页 CSV").click();
  expect((await download).suggestedFilename()).toBe("日历.csv");
  await page.getByRole("button",{name:/详.*情/}).first().click();
  await expect(page.getByText("日历 · 记录详情")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByText("计划任务",{exact:true}).click();
  // 配置「行情与交易」为 5 位 Cron 并启用，随后立即执行、停止并查看单项任务历史日志
  const syncRow = page
    .getByRole("row")
    .filter({ hasText: "行情与交易" })
    .first();
  await syncRow.getByRole("button", { name: /配置/ }).click();
  await page.getByLabel("证券范围").fill("HK.00700, SH.600519, HK.00700");
  await expect(page.locator(".ant-drawer-right:visible").last()).toBeVisible();
  await page.getByText("预览采集范围").click();
  await expect(page.getByText(/已选 2 只/)).toBeVisible();
  await expect(page.getByText(/首次粗估 4 次请求/)).toBeVisible();
  await page.getByText("固定间隔", { exact: true }).click();
  await expect(page.getByText(/频率预览：每 60 分钟/)).toBeVisible();
  await page.getByText("Cron 表达式", { exact: true }).click();
  await page.getByRole("textbox", { name: "Cron 表达式" }).fill("5 18 * * 1-5");
  await expect(page.getByText(/频率预览：Cron · 5 18 \* \* 1-5/)).toBeVisible();
  await page.getByLabel("启用自动调度").click();
  await page.getByRole("button", { name: /保存配置/ }).click();
  await expect(syncRow.getByText(/2 只 · 近 3 年/)).toBeVisible();
  await expect(syncRow.getByText("Cron · 5 18 * * 1-5")).toBeVisible();

  await syncRow.getByRole("button", { name: /立即执行/ }).click();
  await expect(syncRow.getByText("运行中")).toBeVisible();
  await syncRow.getByRole("button", { name: /停止/ }).click();
  await expect(syncRow.getByText("最近已取消")).toBeVisible();

  await syncRow.getByRole("button", { name: /历史日志/ }).click();
  await expect(page.getByText("历史执行日志 · 行情与交易")).toBeVisible();
  await page.locator(".ant-drawer-close").click();

  await page.getByText("凭据与审计", { exact: true }).click();
  await expect(page.getByText("tushare_pro")).toBeVisible();

  const desktop = page.viewportSize()!;
  await page.getByText("保存凭据",{exact:true}).click();
  await expect(page.locator(".ant-drawer-right:visible").getByText("保存数据源凭据")).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  const credential = page.getByRole("dialog", {name:"保存数据源凭据"});
  await expect(credential).toBeVisible();
  expect((await credential.boundingBox())!.width).toBeLessThanOrEqual(390);
  await credential.getByRole("button", {name:/取.*消/}).click();
  await expect(credential).toBeHidden();
  await page.setViewportSize(desktop);
  // 再次通过左侧菜单切回已打开的「数据浏览」Tab，并从抽屉将个股打开为独立动态页签
  await page.getByText("数据浏览", { exact: true }).first().click();
  await page
    .getByRole("row")
    .filter({ hasText: "腾讯控股" })
    .getByText("查看日线")
    .click();
  await expect(page.getByText(/最近 90 条收盘价/)).toBeVisible();
  await page.getByRole("button", { name: /在独立页签打开/ }).click();
  await expect(page.getByRole("tab", { name: /HK\.00700 · 腾讯控股/ })).toBeVisible();

  // 关闭当前个股动态页签与凭据页签
  await page.getByLabel("关闭 HK.00700 · 腾讯控股").click();
  await expect(page.getByRole("tab", { name: /HK\.00700 · 腾讯控股/ })).toHaveCount(0);
  await page.getByLabel("关闭 凭据与审计").click();
  await expect(page.getByRole("tab", { name: /凭据与审计/ })).toHaveCount(0);

  // 打开多主题配置抽屉，切换深色模式、标准蓝主题色、分组标题菜单与混合导航布局，刷新后持久保持
  await page.getByLabel("主题配置").click();
  await page.getByLabel("切换主题色为标准蓝").click();
  await page.getByText("深色", { exact: true }).click();
  await page.getByText("混合导航", { exact: true }).click();
  await page.getByText("分组标题", { exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("tab", { name: /数据浏览/ })).toBeVisible();
  await expect(page.getByText("数据中心", { exact: true })).toBeVisible();

  // 390px 窄屏无横向溢出且可直接退出登录并清理私有页签
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByText("退出登录").click();
  await expect(page.getByLabel("工作台密码")).toBeVisible();
  expect(errors).toEqual([]);
});
