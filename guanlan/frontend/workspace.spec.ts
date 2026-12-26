import { test, expect } from "@playwright/test";

test("个人登录、清单和异步计划", async ({ page }) => {
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!password, "仅在已初始化的独立测试库运行");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("http://127.0.0.1:8710");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByText("新建清单").click();
  const name = "回归" + Date.now();
  await page.getByLabel("名称").fill(name);
  await page.getByPlaceholder(/SH.600519/).fill("SH.600519 HK.00700");
  await page.getByRole("button", { name: /保\s*存/ }).click();
  await expect(page.getByText(name)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByText("生成采集计划").click();
  await expect(page.getByText("已完成").first()).toBeVisible({
    timeout: 10000,
  });
  await page.locator(".ant-table-row-expand-icon").first().click();
  await expect(page.getByText(/HK.00700 ·/)).toBeVisible();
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
  await page.getByText("行情数据", { exact: true }).click();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  const resp = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/daily-sync"),
  );
  await page.getByText("同步日线", { exact: true }).click();
  const id = (await (await resp).json()).id;
  await expect(
    page
      .getByRole("row")
      .filter({
        has: page.getByRole("cell", { name: String(id), exact: true }),
      })
      .first(),
  ).toContainText("已完成", { timeout: 35000 });
  await page.getByText("行情数据", { exact: true }).click();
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
  const jobs = [
    {
      id: 101,
      kind: "plan",
      created: "2026-12-26T06:00:00Z",
      state: "succeeded",
      progress: 100,
      result: [{ mode: "deep", symbol: "HK.00700", years: 10 }],
      error: null,
    },
  ];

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
    if (path === "workspace") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          pools,
          jobs,
          credentials: ["tushare_pro"],
          audit: [{ at: "2026-12-26T06:00:00Z", action: "login" }],
        }),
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

  await page.goto(previewUrl!);
  await page.getByLabel("工作台密码").fill("test-password-123");
  await page.keyboard.press("Enter");
  await expect(page.getByText("核心观察")).toBeVisible();

  // 验证左侧三大分组默认展开可见，并依次通过子菜单打开多个业务 Tab
  await expect(page.getByText("采集管理", { exact: true })).toBeVisible();
  await expect(page.getByText("数据中心", { exact: true })).toBeVisible();
  await expect(page.getByText("系统与安全", { exact: true })).toBeVisible();

  await page.getByText("行情数据", { exact: true }).click();
  await expect(page.getByText("腾讯控股")).toBeVisible();
  await page.getByText("计划任务", { exact: true }).click();
  await expect(page.getByText("已完成").first()).toBeVisible();
  await page.getByText("凭据与审计", { exact: true }).click();
  await expect(page.getByText("tushare_pro")).toBeVisible();

  // 再次通过左侧菜单切回已打开的「行情数据」Tab，并从抽屉将个股打开为独立动态页签
  await page.getByText("行情数据", { exact: true }).click();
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
  await expect(page.getByRole("tab", { name: /行情数据/ })).toBeVisible();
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
