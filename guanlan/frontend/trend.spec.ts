import { test, expect } from "@playwright/test";
import { aggregate, intraday } from "./src/pages/trend";
import type { Bar, CollectedFact } from "./src/types";

test("日线图表预热、平盘及周期合并", () => {
  const bars = Array.from({ length: 21 }, (_, i) => ({
    day: "2026-12-" + String(21 - i).padStart(2, "0"),
    opening: 21 - i,
    closing: 21 - i,
    high: 21 - i,
    low: 21 - i,
    volume: 100,
    provider: "test",
    fetched_at: "",
    currency: "CNY",
  })) as Bar[];
  expect(indicators([...bars].reverse(), 60).at(-1)?.rsi).toBe(100);
  expect(indicators(bars, 60).at(-1)?.rsi).toBe(0);
  expect(indicators(Array(21).fill(bars[0]), 60).at(-1)).toMatchObject({
    kdj: { k: 50, d: 50, j: 50 },
    rsi: 50,
  });
  expect(indicators(bars.slice(0, 8), 60).at(-1)?.kdj).toBeNull();
  expect(aggregate(bars, "周K").at(-2)).toMatchObject({
    opening: 14,
    closing: 20,
    low: 14,
    high: 20,
    volume: 700,
  });
  expect(aggregate(bars, "月K")[0]).toMatchObject({
    opening: 1,
    closing: 21,
    volume: 2100,
  });
});

test("分时使用交易所时间并按时序排列", () => {
  expect(
    intraday([
      { body: { end_at: "2026-01-02T02:20:00Z", close: "13" } },
      { body: { record_id: "2026-01-02 09:35:00", closing: 12 } },
    ] as CollectedFact[]).map((p) => p.day),
  ).toEqual(["09:35", "10:20"]);
});

import { financialRows, profitComparison } from "./src/pages/financial";

test("年度按财报期间识别，支持非自然年港股并排除中报", () => {
  const rows = ["2025-12-31", "2025-03-31", "2025-03-31"].map((date) => ({
    business_date: date,
    body: { report_period: date },
  })) as CollectedFact[];
  const headers = [
    { body: { report_period: "2025-03-31", period: "年报" } },
    { body: { report_period: "2025-12-31", period: "中报" } },
  ] as CollectedFact[];
  expect(
    financialRows(rows, headers, true, "HK").map((r) => r.business_date),
  ).toEqual(["2025-03-31"]);
  expect(
    financialRows(rows, [], true, "SH").map((r) => r.business_date),
  ).toEqual(["2025-12-31"]);
  expect(financialRows(rows, headers, false, "HK")).toHaveLength(2);
});

test("扣非比较保留零值，不跨记录计算差额", () => {
  const income = [
    { body: { report_period: "2025-12-31", parent_profit: 100 } },
  ] as CollectedFact[];
  const metrics = [
    { body: { report_period: "2025-12-31", adjusted_profit: 0 } },
  ] as CollectedFact[];
  expect(profitComparison(income, metrics)[0].body).toMatchObject({
    adjusted_profit: 0,
    profit_gap: null,
  });
  expect(profitComparison(income, [])[0].body.adjusted_profit).toBeUndefined();
  metrics[0].body.parent_profit = -12;
  expect(profitComparison(income, metrics)[0].body.profit_gap).toBe(-12);
});

test("指标历史复用完整预热，截取窗口不改变过去读数", () => {
  const bars = Array.from({ length: 119 }, (_, i) => ({
    day: String(119 - i),
    closing: 100 + Math.sin(i),
    high: 102,
    low: 98,
    volume: 100,
  })) as Bar[];
  const history = indicators(bars, 60);
  expect(history).toHaveLength(60);
  expect(history[0].ma[3].value).not.toBeNull();
  expect(history[0]).toEqual(indicators(bars.slice(0, 60), 60).at(-1));
  expect(indicators(bars.slice(0, 14), 60).every((p) => p.rsi == null)).toBe(
    true,
  );
});

import { indicators } from "./src/pages/trend";
test("副图共用周期，MACD 第 34 期就绪，成交额缺口保留", () => {
  const bars = Array.from({ length: 36 }, (_, i) => ({
    day: new Date(Date.UTC(2026, 0, i + 1)).toISOString().slice(0, 10),
    opening: 10,
    closing: i === 35 ? 12 : 10,
    high: 12,
    low: 10,
    amount: 50,
  }));
  const history = indicators(bars, 36);
  expect(history[32].macd).toBeNull();
  expect(history[33].macd).toEqual({ dif: 0, dea: 0, bar: 0 });
  const dif = 4 / 13 - 4 / 27;
  expect(history[35].macd?.dif).toBeCloseTo(dif);
  expect(history[35].macd?.dea).toBeCloseTo(dif / 5);
  expect(history[35].macd?.bar).toBeCloseTo(1.6 * dif);
  expect(
    aggregate([...bars].reverse(), "月K").map((row) => row.amount),
  ).toEqual([1550, 250]);
  expect(
    aggregate([{ ...bars[1], amount: null }, bars[0]], "周K")[0].amount,
  ).toBeNull();
});
