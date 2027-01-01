import { expect, test } from "@playwright/test";

// 使用独立测试工作台，个股详情需要预置该自选代码。
const pages = [
  ["overview", "市场总览"],
  ["watchlist", "我的自选"],
  ["picks", "每日精选"],
  ["selection", "智能选股"],
  ["dragon/overview", "龙虎榜总览"],
  ["dragon/daily", "每日龙虎榜"],
  ["hot-money/profiles", "席位分析"],
  ["dragon/tracking", "个股追踪"],
  ["dragon/picks", "量化精选"],
  ["dragon/review", "推荐复盘"],
  ["quant", "研究任务"],
  ["quant/factors", "因子中心"],
  ["quant/datasets", "数据集"],
  ["quant/models", "模型中心"],
  ["quant/strategies", "策略库"],
  ["quant/backtests", "回测中心"],
  ["quant/signals", "信号中心"],
  ["jobs", "计划任务"],
  ["global-settings", "全局配置"],
  ["tasks", "任务中心"],
  ["stocks", "股票信息"],
  ["monitor", "数据监控"],
  ["datasets", "数据浏览"],
  ["security", "凭据与审计"],
  ["sentiment", "市场情绪"],
  ["reviews", "盘后复盘"],
  ["screening", "策略筛选"],
  ["market/SH.600001", "SH.600001"],
] as const;
test("全局布局在桌面、平板和手机宽度下保持单一页头和局部滚动", async ({
  page,
}) => {
  const url = process.env.GUANLAN_LAYOUT_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要独立工作台和测试密码");
  test.setTimeout(120000);
  await page.goto(url!);
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  const frame = page.locator(".gl-work-page:visible");
  await expect(frame).toBeVisible();
  for (const [route, title] of pages) {
    await test.step(title, async () => {
      await page.goto(new URL("/#/" + route, url).href);
      await expect(frame.locator("h1")).toHaveText([title]);
      if (route.startsWith("market/"))
        await expect(
          frame.getByText("分组与备注", { exact: true }),
        ).toBeVisible();
      for (const width of [1440, 1024, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.evaluate(
          () =>
            new Promise<void>((done) =>
              requestAnimationFrame(() => requestAnimationFrame(() => done())),
            ),
        );
        await expect
          .poll(
            () =>
              frame.evaluate((el) =>
                Math.max(
                  el.scrollWidth - el.clientWidth,
                  document.documentElement.scrollWidth - window.innerWidth,
                ),
              ),
            { message: title + " " + width },
          )
          .toBeLessThanOrEqual(1);
      }
    });
  }
});
