import { test, expect } from "@playwright/test";
import {
  weighted,
  scenes,
  evaluate,
  analogs,
  outcome,
  seatStudy,
} from "./src/features/stock/decision";
import type { Bar, StockOverview } from "./src/types";
import type { RecordSeat } from "./src/features/overview/data";

test("覆盖、权重和零值独立计算", () => {
  for (const w of Object.values(scenes))
    expect(w.reduce((a, v) => a + v, 0)).toBe(100);
  expect(weighted([0, null], [70, 30]).total).toBe(0);
  expect(weighted([90, null], [69, 31]).total).toBeNull();
  expect(weighted([100, 0], [0, 0]).coverage).toBe(0);
});
test("历史走势不混入当前游资分，未到期不计算收益", () => {
  const bars = Array.from(
    { length: 60 },
    (_, i) => ({ day: String(60 - i), closing: 100 - i }) as Bar,
  );
  const history = evaluate(
    { daily: { bars } } as StockOverview,
    [50, 50, 0, 0, 0, 0, 0, 0],
    undefined,
    90,
  );
  expect(history[0].total).not.toBeNull();
  expect(history[1].total).toBeNull();
  expect(analogs(bars).every((x) => x.i >= 20)).toBe(true);
  expect(outcome(bars, 4, 5)).toBeUndefined();
  expect(outcome(bars, 5, 5)?.gain).toBeCloseTo(100 / 95 - 1);
});
test("没有后续披露时游资方向缺失，有后续净卖时保留零分", () => {
  const row = {
    code: "A",
    day: "2026-03-01",
    buy: 100,
    sell: 0,
    net: 100,
  } as RecordSeat;
  expect(seatStudy(row, [row], undefined, [])?.values[6]).toBeNull();
  expect(
    seatStudy(
      row,
      [{ ...row, day: "2026-03-02", net: -10 }, row],
      undefined,
      [],
    )?.values[6],
  ).toBe(0);
});
