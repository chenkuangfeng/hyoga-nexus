import { numeric } from "./trend";
import type { CollectedFact } from "../types";

/** 以报告期为准。年度优先使用报表标记，缺失时仅对内地股票采用自然年末。 */
export function financialRows(
  rows: CollectedFact[],
  headers: CollectedFact[],
  annual: boolean,
  market: string,
) {
  const byDate = new Map<string, CollectedFact>();
  for (const row of rows) {
    const body = row.body;
    const header = headers.find(
      (h) =>
        (body.report_id != null && h.body.report_id === body.report_id) ||
        (body.report_period != null &&
          body.report_period === h.body.report_period),
    )?.body;
    const date = String(
      body.report_period ?? header?.report_period ?? row.business_date,
    ).slice(0, 10);
    if (!/^\d{4}-\d\d-\d\d$/.test(date) || byDate.has(date)) continue;
    const kind = [
      header?.period,
      body.period,
      body.report_type,
      body.basis,
    ].join(" ");
    const partial =
      /中报|半年|中期|季报|季度|单季|interim|quarter|half.year/i.test(kind);
    const yearly =
      /年报|年度|全年|annual|full.year/i.test(kind) ||
      String(header?.fiscal_year_raw ?? body.fiscal_year_raw) === date.slice(5);
    if (
      annual &&
      (partial || (!yearly && (market === "HK" || !date.endsWith("-12-31"))))
    )
      continue;
    byDate.set(date, { ...row, body: { ...body, report_period: date } });
  }
  return [...byDate.values()]
    .sort((a, b) =>
      String(b.body.report_period).localeCompare(String(a.body.report_period)),
    )
    .slice(0, 6);
}

/** 同期优先保留含两项利润的整条记录，避免跨来源相减，零利润也是有效披露。 */
export function profitComparison(
  income: CollectedFact[],
  indicators: CollectedFact[],
) {
  const byPeriod = new Map<string, CollectedFact>();
  for (const row of [...income, ...indicators]) {
    const date = String(row.body.report_period);
    const parent = numeric(row.body.parent_profit),
      adjusted = numeric(row.body.adjusted_profit);
    if (parent == null && adjusted == null) continue;
    const old = byPeriod.get(date);
    if (
      old &&
      (old.body.profit_gap != null ||
        adjusted == null ||
        (parent == null && numeric(old.body.adjusted_profit) != null))
    )
      continue;
    byPeriod.set(date, {
      ...row,
      body: {
        ...row.body,
        profit_gap:
          parent != null && adjusted != null ? parent - adjusted : null,
      },
    });
  }
  return [...byPeriod.values()]
    .sort((a, b) =>
      String(b.body.report_period).localeCompare(String(a.body.report_period)),
    )
    .slice(0, 6);
}
