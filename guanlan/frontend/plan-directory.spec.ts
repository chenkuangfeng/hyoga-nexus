import { test, expect } from "@playwright/test";

test("浏览和监控共用计划目录，按计划区分同名数据集范围", async ({ page }) => {
  const url = process.env.GUANLAN_PLAN_UI_URL;
  test.skip(!url, "需本地前端地址");
  test.setTimeout(60000);
  const setting = (ds: string, wide = false) => ({
    collection: { datasets: [ds], source: "auto", years: 1, exchanges: wide ? ["SH"] : [] },
    requests_per_minute: 60,
  });
  const plans = [
    { code: "base", name: "基础数据", datasets: ["股本"], configured: { 股本: setting("股本") } },
    { code: "close", name: "收盘行情", datasets: ["日线", "股本", "交易状态"],
      configured: { 日线: setting("日线", true), 股本: setting("股本", true) } },
  ].map(plan => ({ ...plan, active: [], batch: [], batch_only: [] }));
  const scopes: string[] = [];
  await page.route("**/api/v1/**", route => {
    const u = new URL(route.request().url());
    const path = decodeURIComponent(u.pathname.split("/api/v1/")[1]);
    if (path === "workspace") return route.fulfill({ json: {
      jobs: [], watchlist_markets: [], watchlist_symbols: [], audit: [], credentials: [],
    } });
    if (path === "plans") return route.fulfill({ json: plans });
    if (path === "datasets") return route.fulfill({ json: {
      options: Object.fromEntries(["日线","股本","交易状态"].map(ds => [ds, {auto:["SH"]}])), fields: {}, names: {}, public: [],
    } });
    if (path.startsWith("datasets/")) {
      scopes.push(path.split("/")[1] + ":" + u.searchParams.has("universe"));
      return route.fulfill({ json: { rows: [], total: 0, configured: true } });
    }
    if (path === "market-coverage") return route.fulfill({ json: { markets: [] } });
    if (path === "monitor") return route.fulfill({ json: ["日线", "股本", "交易状态"].map(
      dataset => ({ dataset, group: "reference", storage: "Parquet", bytes: 0 })
    ) });
    if (path.startsWith("monitor/")) return route.fulfill({ json: null });
    return route.fulfill({ json: [] });
  });
  const plan = page.locator('.ant-select[aria-label="采集计划"]');
  const dataset = page.locator('.ant-select[aria-label="浏览数据集"]');
  const option = (name: string) => page.locator(".ant-select-item-option:visible")
    .filter({ hasText: new RegExp("^" + name + "$") });
  await page.goto(url + "/#/datasets");
  await expect(plan).toContainText("收盘行情", { timeout: 20000 });
  await dataset.click();
  await expect(option("日线")).toHaveCount(1);
  await option("日线").click();
  await dataset.click();
  await option("股本").click();
  await plan.click();
  await option("基础数据").click();
  await expect(dataset).toContainText("请选择数据集");
  await dataset.click();
  await expect(option("交易状态")).toHaveCount(0);
  await option("股本").click();
  await expect.poll(() => scopes).toEqual(["日线:true", "股本:true", "股本:false"]);
  await page.goto(url + "/#/monitor");
  await page.getByRole("tab", { name: "数据集状态" }).click();
  await plan.click();
  await option("基础数据").click();
  await expect(page.locator("tr[data-row-key]")).toHaveCount(1);
  await expect(page.locator('tr[data-row-key="股本"]')).toBeVisible();
  await plan.click();
  await option("收盘行情").click();
  await expect(page.locator("tr[data-row-key]")).toHaveCount(3);
});
