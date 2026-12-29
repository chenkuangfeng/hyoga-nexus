import { Alert, InputNumber, Space } from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { datasetLabel, type Selection } from "../collection";

export type Pool = "watch" | "dragon" | "picks" | "pending";
export type Rule = {
  pools?: Pool[];
  dragon_days?: number;
  pick_days?: number;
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
/** 旧的龙虎榜包含精选和待结算。展开时保留原有授权，不套用新组合的五日预设。 */
export function poolDraft(rule?: Rule): Rule {
  const scope = rule?.scope;
  if (scope === "dragon" || scope === "union" || scope === "picks") {
    const pools: Pool[] = ["picks", "pending"];
    if (scope !== "picks") pools.unshift("dragon");
    if (scope === "union") pools.unshift("watch");
    return { scope: "mix", pools, dragon_days: 20, pick_days: 10 };
  }
  return {
    scope: scope || "inherit",
    pools: scope === "mix" ? rule?.pools : ["watch"],
    dragon_days: scope === "mix" ? (rule?.dragon_days ?? 5) : 5,
    pick_days: scope === "mix" ? (rule?.pick_days ?? 5) : 5,
  };
}

/** 时间仅决定名单资格，各数据集的历史年限独立生效。 */
export function PoolFields({
  name,
  rule,
  onChange,
}: {
  name: string;
  rule: Rule;
  onChange: (patch: Partial<Rule>) => void;
}) {
  return (
    <Space direction="vertical" size={3}>
      {(["dragon", "picks"] as const).map((value) => {
        if (!rule.pools?.includes(value)) return null;
        const field = value === "dragon" ? "dragon_days" : "pick_days";
        const label = value === "dragon" ? "龙虎榜" : "每日精选";
        return (
          <Space key={value} size={4}>
            {label}近
            <InputNumber
              aria-label={name + label + "交易日数"}
              style={{ width: 70 }}
              size="small"
              min={1}
              precision={0}
              value={rule[field]}
              onChange={(v) => onChange({ [field]: v })}
            />
            个交易日
          </Space>
        );
      })}
    </Space>
  );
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
