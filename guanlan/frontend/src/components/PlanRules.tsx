import { Alert } from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { datasetLabel, type Selection } from "../collection";

export type Pool = "watch" | "dragon" | "picks" | "pending";
export type Rule = {
  pools?: Pool[];
  dragon_days?: number;
  batch_limit?: number;
  scope?: string;
  years?: number;
  source?: string;
  stocks?: string[];
  kind?: string;
  board?: string;
};
export type Rules = Record<string, Rule>;
export const poolOptions = [
  { value: "watch", label: "我的自选" },
  { value: "dragon", label: "龙虎榜" },
  { value: "picks", label: "每日精选" },
  { value: "pending", label: "待结算" },
];
/** 旧的龙虎榜包含精选和待结算。展开时保留原有授权，上榜天数随规则保存。 */
export function poolDraft(rule?: Rule): Rule {
  const scope = rule?.scope;
  if (scope === "market") return { scope, pools: [] };
  if (scope === "dragon" || scope === "union" || scope === "picks") {
    const pools: Pool[] = ["picks", "pending"];
    if (scope !== "picks") pools.unshift("dragon");
    if (scope === "union") pools.unshift("watch");
    return { scope: "mix", pools, dragon_days: rule?.dragon_days };
  }
  return {
    dragon_days: rule?.dragon_days,
    scope: scope || "inherit",
    pools: scope === "mix" ? rule?.pools : ["watch"],
  };
}

/** 单次预览只查询本地水位。 */
export function Estimate({ plan, rate }: { plan: Selection; rate: number }) {
  const q = useQuery({
    queryKey: ["estimate", plan],
    queryFn: () =>
      request<
        Record<
          string,
          { stocks: number; requests: number; covered: number; added: number }
        >
      >("schedules/estimate", "POST", plan),
    retry: false,
  });
  if (!q.data)
    return (
      <div>{q.isError ? "无法估算，请核对范围" : "正在读取本地水位…"}</div>
    );
  return (
    <Alert
      type="info"
      message="按水位首尾和每日一条粗估，分页、稀疏事件及分钟数据偏差较大"
      description={Object.entries(q.data).map(([ds, r]) => (
        <div key={ds}>
          {datasetLabel(ds)} · {r.stocks} 股 · 水位覆盖 {r.covered} 项 · 约{" "}
          {r.requests} 次 · 新增约 {r.added} 条 · 按限速约{" "}
          {Math.ceil((60 * r.requests) / rate)} 秒
        </div>
      ))}
    />
  );
}
