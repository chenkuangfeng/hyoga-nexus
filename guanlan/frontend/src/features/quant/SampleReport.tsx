import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, DatePicker, Flex, Select, Spin, Tag } from "antd";
import { request } from "../../api";
import { Grid } from "../../review/shared";
import { FactorLab, type LabSnapshot } from "../../pages/FactorLab";
type Row = Record<string, unknown>;
type Entry = { day: string; edition: string; settlement: Row[] | null };
type Report = {
  payload: LabSnapshot & {
    backtest: Row[];
    selected: { stock_label: string; cases: Row[] }[];
    counts: Row;
  };
};
const metrics = {
  n: "有效样本",
  win: "盈利率（%）",
  gain: "均值（%）",
  risk: "亏损≥5%（%）",
};
/** 已发布报告与按日期回放共用查询，仅渲染当前研究功能的结果。 */
export function SampleReport({ lab }: { lab: boolean }) {
  const [market, setMarket] = useState("SH");
  const [choice, setChoice] = useState("");
  const directory = useQuery({
    queryKey: ["dragon", market],
    queryFn: () =>
      request<{ rows: Entry[]; performance: Row[] }>("dragon?market=" + market),
  });
  const entries = directory.data?.rows ?? [];
  const key = (r: Entry) => r.day + " " + r.edition;
  const value = choice || (entries.length ? key(entries[0]) : "");
  const [day, edition] = value.split(" ");
  const query = new URLSearchParams({ market, day, edition }).toString();
  const result = useQuery({
    queryKey: ["dragon", query],
    enabled: !!value,
    retry: false,
    queryFn: () => request<Report>("dragon/report?" + query),
  });
  const d = result.data?.payload;
  return (
    <Flex vertical gap={12}>
      <Flex gap={10} wrap align="center">
        <Tag>龙虎榜上榜样本</Tag>
        <Select
          value={market}
          onChange={(v) => {
            setChoice("");
            setMarket(v);
          }}
          options={["SH", "SZ", "BJ"].map((value, i) => ({
            value,
            label: ["沪市", "深市", "北交所"][i],
          }))}
        />
        <Select
          style={{ width: 230 }}
          placeholder="选择已发布报告"
          value={edition === "replay" ? undefined : value || undefined}
          options={entries.map((r) => ({ label: key(r), value: key(r) }))}
          onChange={setChoice}
        />
        <DatePicker
          placeholder="选择日期回放"
          value={null}
          onChange={(_, v) => v && setChoice(v + " replay")}
        />
        {edition === "replay" && <Tag>{day} 回放 · 含后续修订</Tag>}
      </Flex>
      {(directory.isLoading || result.isLoading) && <Spin />}
      {(directory.error || result.error) && (
        <Alert type="error" message="读取失败，请检查日期与数据覆盖" />
      )}
      {!value && !directory.isLoading && (
        <Alert message="暂无已发布报告，可选择历史日期回放。" />
      )}
      {d &&
        (lab ? (
          <FactorLab key={query} snapshot={d} />
        ) : (
          <>
            <Grid rows={d.backtest} fields={{ group: "分组", ...metrics }} />
            <details>
              <summary>相似案例</summary>
              <Grid
                rows={d.selected.flatMap((r) =>
                  r.cases.map((c) => ({ ...c, target: r.stock_label })),
                )}
                fields={{
                  target: "入选股票",
                  day: "相似日期",
                  stock_label: "样本股票",
                  style: "形态",
                  profit: "净收益（%）",
                }}
              />
            </details>
            <details>
              <summary>历史版本验证</summary>
              <Grid
                rows={directory.data?.performance ?? []}
                fields={{
                  group: "版本与方法",
                  ...metrics,
                  excluded: "排除数",
                  brier: "Brier 分数",
                }}
              />
              <Grid
                rows={entries.flatMap((r) =>
                  (r.settlement ?? []).map((x) => ({
                    ...x,
                    day: r.day,
                    edition: r.edition,
                  })),
                )}
                fields={{
                  day: "交易日",
                  edition: "版本",
                  stock_label: "股票",
                  status: "结算状态",
                  profit: "净收益（%）",
                }}
              />
            </details>
          </>
        ))}
    </Flex>
  );
}
