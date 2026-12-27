/** 指标元数据来自服务端白名单。百分比输入 5 表示 5%。 */
export interface Metric {
  key: string;
  category: string;
  label: string;
  unit: string;
  daily: boolean;
}
export type Logic = "all" | "any";
export const operations = {
  gt: "大于",
  ge: "大于等于",
  lt: "小于",
  le: "小于等于",
  eq: "等于",
  between: "介于",
  above: "高于指标",
  below: "低于指标",
  cross_up: "上穿",
  cross_down: "下穿",
  high: "创新高",
  low: "创新低",
  multiple: "不低于前期均量倍数",
  top: "市场排名前",
};
export type Op = keyof typeof operations;
export interface Rule {
  field: string;
  op: Op;
  value: number;
  upper: number;
  days: number;
  mode: Logic;
  other?: string | null;
}
export interface Block {
  logic: Logic;
  rules: Rule[];
}
export interface Screen {
  universe?: boolean;
  exclude_st?: boolean;
  exclude_suspended?: boolean;
  groups: number[];
  markets: string[];
  boards: string[];
  logic: Logic;
  blocks: Block[];
}
export interface Strategy {
  id: number;
  name: string;
  pinned: boolean;
  spec: Screen;
}
export interface Catalog {
  groups: { id: number; name: string; count: number }[];
  boards: string[];
  metrics: Metric[];
  strategies: Strategy[];
}
export interface ResultRow {
  symbol: string;
  name: string;
  market: string;
  day: string | null;
  status: "hit" | "miss" | "missing";
  values: Record<string, number | null>;
  dates: Record<string, string>;
  estimated?: string[];
  missing: string[];
}
export interface Result {
  rows: ResultRow[];
  fields: string[];
  dates: Record<string, string | null>;
}

export const rule = (
  field = "close",
  op: Op = "gt",
  value = 0,
  other?: string,
  days = 1,
): Rule => ({ field, op, value, upper: value, other, days, mode: "all" });
export const preset: Record<string, Rule[]> = {
  "KDJ 金叉": [rule("k", "cross_up", 0, "d")],
  "MACD 金叉": [rule("dif", "cross_up", 0, "dea")],
  均线多头: [rule("ma5", "above", 0, "ma10"), rule("ma10", "above", 0, "ma20")],
  放量突破: [
    rule("volume", "multiple", 2, undefined, 5),
    rule("close", "high", 0, undefined, 20),
  ],
  主力连续流入: [rule("main_net", "gt", 0, undefined, 3)],
  低市盈率: [rule("pe", "gt"), rule("pe", "lt", 15)],
};
export const initial = (): Screen => ({
  markets: [],
  groups: [],
  boards: [],
  logic: "all",
  blocks: [{ logic: "all", rules: preset["KDJ 金叉"] }],
});
export const states = { hit: "命中", miss: "未命中", missing: "数据不足" };
export const markets: Record<string, string> = {
  SH: "沪市",
  SZ: "深市",
  BJ: "北交所",
  HK: "港股",
};

/** 用户文本作为普通单元格写入，避免表格软件执行公式。 */
export function exportRows(
  rows: ResultRow[],
  fields: Metric[],
  status: ResultRow["status"],
) {
  const cell = (v: unknown) => {
    let text = String(v ?? "");
    if (typeof v === "string" && /^\s*[=+@-]/.test(v)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  };
  const lines = [
    [
      "证券代码",
      "名称",
      "日期",
      "状态",
      ...fields.flatMap((m) => [
        m.label + "（" + m.unit + "）",
        m.label + "日期",
      ]),
      "推算字段",
      "缺失原因",
    ],
    ...rows.map((r) => [
      r.symbol,
      r.name,
      r.day,
      states[r.status],
      ...fields.flatMap((m) => [r.values[m.key], r.dates[m.key]]),
      fields.filter(m => r.estimated?.includes(m.key)).map(m=>m.label).join("、"),
      r.missing.join("；"),
    ]),
  ];
  const url = URL.createObjectURL(
    new Blob(
      ["\ufeff" + lines.map((line) => line.map(cell).join(",")).join("\r\n")],
      { type: "text/csv;charset=utf-8" },
    ),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "条件选股-" + states[status] + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
