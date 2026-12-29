import { Alert } from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { datasetLabel, type Selection } from "../collection";

export type Rule = {
  scope?: string;
  years?: number;
  source?: string;
  stocks?: string[];
  kind?: string;
  board?: string;
};
export type Rules = Record<string, Rule>;
export const scopes: Record<string, string> = {
  inherit: "我的自选",
  watch: "我的自选",
  dragon: "龙虎榜",
  union: "自选＋龙虎榜",
  picks: "每日精选",
  stocks: "指定股票",
  board: "指定板块",
};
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
