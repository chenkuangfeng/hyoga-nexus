import { test, expect } from "@playwright/test";
import { measureTrend } from "./src/pages/trend";

test("趋势分只使用最近 21 条有效收盘价", () => {
  const up = Array.from({ length: 21 }, (_, i) => 21 - i);
  expect(measureTrend([...up, 900])).toMatchObject({
    score: 100,
    rises: 20,
    drawdown: 0,
  });
  expect(measureTrend(up.reverse())).toMatchObject({ score: 0, falls: 20 });
  expect(measureTrend(Array(21).fill(10))).toMatchObject({
    score: 50,
    change: 0,
  });
  expect(measureTrend(up.slice(1))).toBeNull();
  expect(measureTrend([0, ...up])).toBeNull();
  expect(measureTrend([NaN, ...up])).toBeNull();
});

test("回撤按先高后低计算，反弹不抹去历史跌幅", () => {
  const trend = measureTrend([15, 10, 20, ...Array(18).fill(10)]);
  expect(trend).toMatchObject({ score: 60, change: 0.5, drawdown: 0.5 });
});

import { aggregate, analyze, intraday } from "./src/pages/trend";
import type { Bar, CollectedFact } from "./src/types";

test("日线综合分与指标预热、平盘及缺量", () => {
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
  expect(analyze(bars)).toMatchObject({ score: 100, rsi: 100, volume: 100 });
  expect(analyze([...bars].reverse()).score).toBe(0);
  expect(analyze(Array(21).fill(bars[0]))).toMatchObject({
    score: 50,
    kdj: { k: 50, d: 50, j: 50 },
    rsi: 50,
  });
  expect(analyze(bars.slice(0, 8)).kdj).toBeNull();
  expect(
    analyze([{ ...bars[0], volume: null }, ...bars.slice(1)]).score,
  ).toBeNull();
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
  const result = analyze(bars);
  expect(result.history).toHaveLength(60);
  expect(result.history[0].ma[3].value).not.toBeNull();
  const past = analyze(bars.slice(59));
  expect(result.history[0]).toMatchObject({
    kdj: past.kdj,
    rsi: past.rsi,
    ma: past.ma,
  });
  expect(result.history.at(-1)).toMatchObject({
    rsi: result.rsi,
    kdj: result.kdj,
    ma: result.ma,
  });
  expect(analyze(bars.slice(0, 14)).history.every((p) => p.rsi == null)).toBe(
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
