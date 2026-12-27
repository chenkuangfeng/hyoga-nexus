import { test, expect } from "@playwright/test";
import { measureTrend } from "./src/pages/trend";

test("趋势分只使用最近 21 条有效收盘价", () => {
  const up = Array.from({ length: 21 }, (_, i) => 21 - i);
  expect(measureTrend([...up, 900])).toMatchObject({ score: 100, rises: 20, drawdown: 0 });
  expect(measureTrend(up.reverse())).toMatchObject({ score: 0, falls: 20 });
  expect(measureTrend(Array(21).fill(10))).toMatchObject({ score: 50, change: 0 });
  expect(measureTrend(up.slice(1))).toBeNull();
  expect(measureTrend([0, ...up])).toBeNull();
  expect(measureTrend([NaN, ...up])).toBeNull();
});

test("回撤按先高后低计算，反弹不抹去历史跌幅", () => {
  const trend = measureTrend([15, 10, 20, ...Array(18).fill(10)]);
  expect(trend).toMatchObject({ score: 60, change: 0.5, drawdown: 0.5 });
});
