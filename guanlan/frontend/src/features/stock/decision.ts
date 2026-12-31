import type { Bar, StockOverview } from "../../types";
import type { Data, RecordSeat } from "../overview/data";

export type Signal = {
  day: string;
  id: number;
  version?: number;
  value: number;
  rank?: number;
  target?: string;
  horizon?: number;
  size?: number;
  percentile?: number | null;
};
type Values = Record<string, number | null | undefined>;
export type Research = {
  signals: Signal[];
  scales?: number[];
  industry?: string | null;
  ranks?: Record<string, (number | null)[]>;
  scores: { day: string; scores: Values; factors: Values }[];
};
export const dimensions = [
  "技术",
  "游资",
  "资金",
  "量化",
  "情绪",
  "基本面",
  "估值",
  "风险",
];
export const scenes: Record<string, number[]> = {
  超短线: [20, 25, 15, 15, 15, 0, 0, 10],
  短线: [20, 15, 15, 20, 10, 5, 5, 10],
  波段: [25, 5, 15, 20, 10, 10, 5, 10],
  中长期: [10, 0, 10, 15, 5, 30, 20, 10],
};
const clamp = (n: number) => Math.min(100, Math.max(0, n));
export const mean = (a: number[]) =>
  a.length ? a.reduce((s, v) => s + v, 0) / a.length : null;
export const fmt = (v?: number | null) =>
  v == null || !Number.isFinite(v) ? "—" : v.toFixed(1);
export const horizons = [1, 3, 5, 10, 20];
/** 空值不计入分母，覆盖率以配置权重之和为基准。 */
export function weighted(
  values: (number | null | undefined)[],
  weights: number[],
) {
  const valid = values.map((v, i) => (Number.isFinite(v) ? weights[i] : 0));
  const used = valid.reduce((s, v) => s + v, 0),
    total = weights.reduce((s, v) => s + v, 0);
  const coverage = total ? (100 * used) / total : 0;
  const contributions = valid.map((w, i) =>
    w ? (w * values[i]!) / used : null,
  );
  return {
    coverage,
    contributions,
    total:
      coverage >= 70
        ? contributions.reduce<number>((s, v) => s + (v ?? 0), 0)
        : null,
  };
}
/** 输入按日期降序。每个历史样本只使用当日及更早的价格计算特征。 */
function technical(b: Bar[], i: number) {
  const w = b.slice(i, i + 20);
  if (w.length < 20 || w.some((x) => !(x.closing > 0))) return;
  const p = w[0].closing,
    m5 = mean(w.slice(0, 5).map((r) => r.closing))!,
    m20 = mean(w.map((r) => r.closing))!;
  const momentum = p / w[5].closing - 1,
    trend = p / m20 - 1;
  const drawdown = 1 - p / Math.max(...w.map((r) => r.closing));
  return {
    momentum,
    trend,
    drawdown,
    m5,
    m20,
    技术: clamp(50 + trend * 250 + momentum * 200 + (m5 / m20 - 1) * 200),
    风险: clamp(100 - 500 * drawdown),
  };
}
/** 收益从观察日收盘开始，未到期或价格缺失时不计样本。 */
export function outcome(b: Bar[], i: number, h: number) {
  if (i < h) return;
  const path = b
    .slice(i - h, i + 1)
    .reverse()
    .map((r) => r.closing);
  if (path.some((p) => !(p > 0))) return;
  let peak = path[0],
    dd = 0;
  for (const p of path) {
    peak = Math.max(p, peak);
    dd = Math.min(dd, p / peak - 1);
  }
  return { gain: path[h] / path[0] - 1, dd };
}
export function analogs(b: Bar[]) {
  const now = technical(b, 0);
  if (!now) return [];
  return b
    .flatMap((r, i) => {
      const t = technical(b, i);
      if (!t || i < 20) return [];
      return [
        {
          day: r.day,
          i,
          distance: Math.hypot(
            t.trend - now.trend,
            t.momentum - now.momentum,
            t.drawdown - now.drawdown,
          ),
        },
      ];
    })
    .sort((a, b) => a.distance - b.distance)
    .slice(0, 20);
}
export const seatLabels = [
  "席位历史",
  "净买强度",
  "持续净买",
  "同向协同",
  "相似样本",
  "题材匹配",
  "后续方向",
];
export const seatWeights = [20, 20, 15, 10, 10, 10, 15];
/** 仅评价所选席位在该股的披露，缺少后续披露不等于离场。 */
export function seatStudy(
  entry: RecordSeat | undefined,
  rows: RecordSeat[],
  panel: Data | undefined,
  b: Bar[],
) {
  if (!entry?.code) return;
  const profile = panel?.profiles?.find((p) => p.code === entry.code);
  const prior = rows.filter(
    (r) => r.code === entry.code && r.day <= entry.day && r.net != null,
  );
  const later = rows.find(
    (r) => r.code === entry.code && r.day > entry.day && r.net != null,
  );
  const same = rows.filter(
    (r) => r.day === entry.day && r.net != null && r.code !== entry.code,
  );
  const history = profile?.performance?.find((p) => p.period === 5);
  const themes = (panel?.seats ?? []).filter(
    (r) => r.code === entry.code && r.day < entry.day && r.theme && r.net > 0,
  );
  const samples = prior.flatMap((r) => {
    if (r.day === entry.day || r.net! <= 0) return [];
    const i = b.findIndex((x) => x.day === r.day);
    const result = outcome(b, i, 5);
    return result && b[i - 5].day <= entry.day ? [result.gain] : [];
  });
  const ratio = (a: RecordSeat[]) =>
    a.length ? (100 * a.filter((r) => r.net! > 0).length) / a.length : null;
  const gross = (entry.buy ?? 0) + (entry.sell ?? 0);
  const values = [
    history?.positive != null ? 100 * history.positive : null,
    gross && entry.net != null ? 50 + (50 * entry.net) / gross : null,
    prior.length >= 2 ? ratio(prior.slice(0, 5)) : null,
    ratio(same),
    samples.length
      ? (100 * samples.filter((v) => v > 0).length) / samples.length
      : null,
    entry.theme && themes.length
      ? (100 * themes.filter((r) => r.theme === entry.theme).length) /
        themes.length
      : null,
    later ? (later.net! > 0 ? 100 : later.net! < 0 ? 0 : 50) : null,
  ];
  return {
    ...weighted(values, seatWeights),
    values,
    later,
    samples: samples.length,
    history: history?.samples,
    prior: prior.length,
  };
}
/** 仅使用同日截面。当前游资表现没有逐日快照，禁止回填历史。 */
export function evaluate(
  data: StockOverview,
  weights: number[],
  market?: Data,
  hot?: number | null,
) {
  const b = data.daily.bars,
    research = data.research;
  const byDay = new Map(research?.scores.map((s) => [s.day, s]));
  const history = b.map((r, i) => {
    const tech = technical(b, i),
      saved = byDay.get(r.day);
    const breadth =
      market?.breadth?.filter((x) => x.stamp === r.day && x.up + x.down > 0) ??
      [];
    const signal = research?.signals.find(
      (x) => x.day === r.day && x.percentile != null,
    );
    const scores: Values = { 技术: tech?.技术, 风险: tech?.风险 };
    for (const [key, v] of Object.entries(saved?.scores ?? {}))
      if (v != null) scores[key] = v;
    if (scores["资金"] == null) {
      const days = b.slice(i, i + 5);
      const flows = days.map(
        (x) =>
          data.flows?.资金分档?.find(
            (f) => f.business_date === x.day && f.body.bucket === "主力",
          )?.body.net,
      );
      if (
        days.length === 5 &&
        days.every((x) => x.amount != null && x.amount > 0) &&
        flows.every((n) => typeof n === "number" && Number.isFinite(n))
      ) {
        scores["资金"] = clamp(
          50 +
            (500 * (flows as number[]).reduce((s, v) => s + v, 0)) /
              days.reduce((s, x) => s + x.amount!, 0),
        );
      }
    }
    scores["情绪"] = mean(breadth.map((x) => (100 * x.up) / (x.up + x.down)));
    scores["量化"] = signal?.percentile;
    scores["游资"] = i === 0 ? hot : null;
    const values = dimensions.map((k) => scores[k]);
    const result = weighted(values, weights);
    return {
      ...result,
      values,
      total: scores["技术"] == null ? null : result.total,
      day: r.day,
      price: r.closing,
      tech,
      i,
    };
  });
  return history;
}
