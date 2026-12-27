import { Table, Typography } from "antd";
import type { ReactNode } from "react";

export type DataRow = Record<string, unknown>;
export type Rule = {
  kind: string;
  label: string;
  threshold?: number;
  active?: boolean;
  text?: string;
  group?: string;
  status?: string;
  scheduled?: string;
  symbol?: string;
  url?: string;
};
export type Scope = {
  market: string;
  day: string;
  mode: string;
  symbols: string[];
  window: number;
  stock_weights?: Record<string, number>;
  theme_weights?: Record<string, number>;
  weights?: Record<string, number>;
};
export type Index = {
  symbols: string[];
  stock_weights: Record<string, number>;
  theme_weights: Record<string, number>;
  weights: Record<string, number>;
  records: Rule[];
  versions: {
    id: number;
    market: string;
    day: string;
    scope: string;
    symbols: string[];
    created_at: string;
  }[];
  cases: {
    id: number;
    snapshot_id: number;
    judgment: string;
    symbols: string[];
    revealed_at: string | null;
    criteria: string;
  }[];
  alerts: { id: number; message: string; snapshot_id: number }[];
};
export type Heat = {
  key: string;
  day: string;
  name?: string;
  level?: number;
  score: number | null;
  rank: number | null;
  top: number | null;
  roles?: string[];
  themes?: string[];
  version: string;
  stage?: string;
  raw: Record<string, number | null>;
  parts: Record<string, number>;
  members?: string[];
  facts?: DataRow[];
  history: DataRow[];
};
export type Seat = {
  code: string | null;
  name: string;
  symbol: string;
  day: string;
  net: number | null;
  window: string;
  themes: string[];
  watched: boolean;
  details: DataRow[];
  roles?: string[];
  level?: number;
};
export type Person = {
  code: string;
  name: string;
  performance: DataRow[];
  styles: DataRow[];
  drift: DataRow[];
  history: Seat[];
};
export type Evidence = {
  symbol: string;
  day: string;
  title: string;
  category: string;
  opposite: boolean;
  sources: { url?: string; provider: string }[];
};
export type Point = {
  day: string;
  raw: Record<string, number | null>;
  score: number | null;
  stage: string;
  duration: number;
  version: string;
  parts: Record<string, number>;
  evidence: string[];
  counter: string[];
};
export type Report = {
  spec: Scope;
  version: string;
  first: string;
  sessions: number;
  blocked: boolean;
  gaps: string[];
  budget: {
    expected: number | null;
    valid: number | null;
    suspended: number | null;
    missing: string[];
    estimated_rows: number;
  };
  coverage: Record<string, DataRow>;
  summary: DataRow;
  cycle: {
    history: Point[];
    similar: DataRow[];
    comparison: DataRow[];
    weights: Record<string, number>;
  };
  money: DataRow[];
  preferences: DataRow[];
  ladder: DataRow[];
  trend: DataRow[];
  auctions: DataRow[];
  effects: DataRow[];
  risks: DataRow[];
  themes: Heat[];
  stocks: Heat[];
  evidence: Evidence[];
  calendar: Rule[];
  seats: Seat[];
  events: DataRow[];
  profiles: Person[];
  rotation: DataRow[];
  graph: { a: string; b: string; events: DataRow[] }[];
  alerts: DataRow[];
  stage: string;
  dates: string[];
};
export type Snapshot = { id: number | null; payload: Report };
export type Outcome = {
  benchmark?: string;
  samples: DataRow[];
  summary: DataRow[];
};
export const modes: Record<string, string> = {
  lightweight: "轻量",
  pool: "指定清单",
  full: "完整市场",
};
export const exchanges: Record<string, string> = {
  SH: "沪市",
  SZ: "深市",
  BJ: "北交所",
  HK: "港股",
};
export const options = (map: Record<string, string>) =>
  Object.entries(map).map(([value, label]) => ({ value, label }));
export function show(value: unknown, format = "") {
  if (value == null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "number")
    return format === "%"
      ? (value * 100).toFixed(2) + "%"
      : value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  if (Array.isArray(value)) return value.join("、") || "—";
  return String(value);
}

/** 研究表格按字段类型排序，行展开保留原样本和来源。字段末尾 % 表示小数比。 */
export function Grid<T extends object>({
  rows,
  fields,
  expand,
  action,
}: {
  rows: T[];
  fields: Record<string, string>;
  expand?: (row: T) => ReactNode;
  action?: (row: T) => ReactNode;
}) {
  const cols = Object.entries(fields);
  const data = rows.map((row, i) => ({ row, i }));
  return (
    <Table
      size="small"
      dataSource={data}
      rowKey="i"
      pagination={
        rows.length > 10 ? { pageSize: 10, showSizeChanger: false } : false
      }
      scroll={{ x: Math.max(460, cols.length * 126) }}
      locale={{ emptyText: "暂无可用样本" }}
      expandable={
        expand ? { expandedRowRender: (r) => expand(r.row) } : undefined
      }
      columns={[
        ...cols.map(([field, title]) => {
          const value = (item: (typeof data)[number]) =>
            field
              .split(".")
              .reduce<unknown>((v, k) => (v as DataRow)?.[k], item.row);
          return {
            title: title.replace(/%$/, ""),
            key: field,
            sorter: (a: (typeof data)[number], b: (typeof data)[number]) => {
              const x = value(a),
                y = value(b);
              return typeof x === "number" && typeof y === "number"
                ? x - y
                : String(x ?? "").localeCompare(String(y ?? ""));
            },
            render: (_: unknown, r: (typeof data)[number]) =>
              show(value(r), title.endsWith("%") ? "%" : ""),
          };
        }),
        ...(action
          ? [
              {
                title: "操作",
                key: "action",
                render: (_: unknown, r: (typeof data)[number]) => action(r.row),
              },
            ]
          : []),
      ]}
    />
  );
}

/** JSON 保留缺失原因和版本，不把证券代码作为电子表格公式处理。 */
export function download(name: string, value: unknown) {
  const anchor = document.createElement("a");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  anchor.href = url;
  anchor.download = name + ".json";
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export const Hint = Typography.Text;
