import { expect, test } from "@playwright/test";

/** 配合 test_dragon.seed 的隔离库快照，验证发布版和历史回放。 */
test("龙虎榜研究与相似案例", async ({ page }) => {
  test.setTimeout(80000);
  const url = process.env.GUANLAN_DRAGON_URL;
  const password = process.env.GUANLAN_E2E_PASSWORD;
  test.skip(!url || !password, "需要龙虎榜隔离样本");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url + "/#/dragon");
  await page.getByLabel("工作台密码").fill(password!);
  await page.keyboard.press("Enter");
  await page.getByText("龙虎榜原始报告", { exact: true }).click();
  await expect(page.getByText("样本题材", { exact: true })).toBeVisible();
  await page.locator(".ant-table-row-expand-icon").first().click();
  await expect(
    page.getByRole("columnheader", { name: "相似日期", exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/#\/picks$/);
  await page.getByRole("link", { name: "龙虎榜总览" }).click();
  await page.getByRole("tab", { name: "个股资金博弈" }).click();
  await expect(page.getByText(/仅汇总单日榜/)).toBeVisible();
  await page.getByRole("link", { name: "游资看板" }).click();
  await page.getByRole("tab", { name: "共买关系" }).click();
  await expect(page.getByRole("img", { name: /共买次数/ })).toBeVisible();
  await page.getByRole("tab", { name: "席位档案与排名" }).click();
  await page.getByPlaceholder("搜索营业部或席位代码").fill("样本A");
  await expect(
    page
      .getByRole("tabpanel", { name: "席位档案与排名" })
      .getByRole("cell", { name: "样本A", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("tabpanel", { name: "席位档案与排名" })
    .getByRole("button", { name: "展开行" })
    .first()
    .click();
  await page.getByRole("textbox", { name: /研究别名/ }).fill("示例标签");
  await page.getByRole("textbox", { name: /依据/ }).fill("隔离测试");
  await page.getByRole("button", { name: "保存标注" }).click();
  await expect(page.getByText("已保存", { exact: true })).toBeVisible();
  await page.goto(url + "/#/quant/backtests");
  await page.getByRole("combobox", { name: "研究方式" }).press("Enter");
  await page.getByText("历史样本回放", { exact: true }).click();
  await expect(page.getByText("历史版本验证")).toBeVisible();
  await page.goto(url + "/#/quant/lab");
  await page.getByRole("combobox", { name: "研究方式" }).press("Enter");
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
