/** 目标配置沿用后端百分数单位。只传当前目标使用的参数。 */
export type TargetSpec = {
  target: string;
  horizon: number;
  threshold_pct?: number;
  neutral_pct?: number;
  top_k?: number;
  profit_pct?: number;
  loss_pct?: number;
  scale_barriers?: boolean;
};
const names: Record<string, string> = {
  excess: "同池等权超额收益",
  return: "绝对收益率",
  industry_excess: "行业超额收益",
  peak: "区间最高收益率",
  up: "上涨概率",
  threshold: "收益达标概率",
  outperform: "跑赢同池概率",
  topk: "前 K 名概率",
  percentile: "收益率百分位",
  adverse: "区间最大浮亏",
  volatility: "未来波动率",
  direction: "涨跌三分类",
  barrier: "三重障碍",
};
export const groups = Object.entries({
  收益: ["excess", "return", "industry_excess", "peak"],
  概率: ["up", "threshold", "outperform", "topk"],
  排名: ["percentile"],
  风险: ["adverse", "volatility"],
  方向与路径: ["direction", "barrier"],
}).map(([label, keys]) => ({
  label,
  options: keys.map((value) => ({ value, label: names[value] })),
}));
export function loss(kind?: string) {
  if (kind === "barrier" || kind === "direction") return "multiclass";
  return ["up", "threshold", "outperform", "topk"].includes(kind ?? "")
    ? "binary"
    : "mse";
}
export const knownTarget = (k: string) => Object.hasOwn(names, k);
export function options(m: TargetSpec) {
  switch (m.target) {
    case "threshold":
      return { threshold_pct: m.threshold_pct ?? 3 };
    case "direction":
      return { neutral_pct: m.neutral_pct ?? 1 };
    case "topk":
      return { top_k: m.top_k ?? 10 };
    case "barrier":
      return {
        profit_pct: m.profit_pct ?? 8,
        loss_pct: m.loss_pct ?? 4,
        scale_barriers: m.scale_barriers ?? false,
      };
    default:
      return {};
  }
}
export function target(m: string | TargetSpec) {
  if (typeof m === "string") return names[m] ?? m;
  const p = options(m);
  switch (m.target) {
    case "threshold":
      return "到期收益 > " + p.threshold_pct + "% 的概率";
    case "topk":
      return "前 " + p.top_k + " 名概率";
    case "direction":
      return "涨跌三分类 · 震荡 ±" + p.neutral_pct + "%";
    case "barrier":
      return (
        "三重障碍 · 止盈 " +
        p.profit_pct +
        "% / 止损 " +
        p.loss_pct +
        "%" +
        (p.scale_barriers ? " · 波动调整" : "")
      );
    default:
      return names[m.target] ?? m.target;
  }
}
