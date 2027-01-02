import { expect, test } from "@playwright/test";

test("工作台共用请求报告非 JSON 错误及数据库故障", async ({ page }) => {
  const url = process.env.GUANLAN_VITE_URL;
  test.skip(!url, "需本地 Vite 开发服务");
  await page.route("**/probe.html", route => route.fulfill({ contentType: "text/html", body: "<html></html>" }));
  await page.goto(url + "/probe.html");
  const id = "a".repeat(32);
  for (const [status, body, hint] of [
    [500, "Internal Server Error", "API 日志"],
    [502, "<html>PRIVATE</html>", "网关"],
    [200, "<html>PRIVATE</html>", "有效 JSON"],
    [503, '{"detail":"database_schema_unavailable"}', "迁移版本"],
    [500, '{"detail":"PRIVATE"}', "API 日志"],
  ] as const) {
    await page.route("**/api/v1/**", route => route.fulfill({
      status, body, headers: { "X-Request-Id": id },
    }), { times: 1 });
    const message = await page.evaluate(async () => {
      const { request } = await import("/src/api.ts");
      return request("dragon/seats?token=PRIVATE").catch((e: Error) => e.message);
    });
    expect(message).toContain("HTTP " + status);
    expect(message).toContain(id);
    expect(message).toContain(hint);
    expect(message).not.toMatch(/PRIVATE|Unexpected token|Internal Server/);
  }
});
