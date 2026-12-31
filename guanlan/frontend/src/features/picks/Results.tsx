import { Table, Tag } from "antd";
export type Pick = {
  symbol: string;
  matched?: string[];
  name: string;
  sector: string;
  horizon: number;
  excluded: string;
  scores: Record<string, number>;
  quant: { score: number; parts: Record<string, number> } | null;
  event: { edition: string; score: number; style: string } | null;
  day?: string;
  gain?: number | null;
};
/** 在试跑与发布快照中使用同一逐股说明。 */
export function Results({
  rows,
  preview = false,
}: {
  rows: Pick[];
  preview?: boolean;
}) {
  return (
    <Table<Pick>
      size="small"
      scroll={{ x: 760 }}
      rowKey={(r) => (r.day ?? "") + r.symbol}
      dataSource={rows}
      expandable={{
        expandedRowRender: (r) => (
          <div>
            {r.matched && <p>附加策略命中　{r.matched.join(" · ") || "无"}</p>}
            策略命中　
            {Object.entries(r.scores)
              .map(([k, v]) => k + " " + v)
              .join(" · ")}
            <p>
              量化分位　
              {r.quant
                ? Object.entries(r.quant.parts)
                    .map(([k, v]) => k + " " + v)
                    .join(" · ")
                : "无"}
            </p>
            {r.event && (
              <p>
                龙虎榜 {r.event.edition}　{r.event.style}　规则分{" "}
                {r.event.score}
              </p>
            )}
            风控　{r.excluded || "通过"}
          </div>
        ),
      }}
      columns={[
        { title: "日期", dataIndex: "day" },
        {
          title: "证券",
          render: (_, r) => (
            <a href={"#/market/" + r.symbol}>
              {r.name} {r.symbol}
            </a>
          ),
        },
        { title: "行业", dataIndex: "sector" },
        {
          title: "入选依据",
          render: (_, r) =>
            Object.keys(r.scores).map((k) => <Tag key={k}>{k}</Tag>),
        },
        { title: "量化分", render: (_, r) => r.quant?.score ?? "—" },
        {
          title: "验证",
          render: (_, r) => (r.horizon === 3 ? "龙虎榜 T+3" : "普通 T+5"),
        },
        {
          title: preview ? "结果" : "观察收益",
          render: (_, r) =>
            preview
              ? r.excluded || "入选"
              : r.gain === undefined
                ? "未结算"
                : r.gain === null
                  ? "缺价"
                  : (100 * r.gain).toFixed(2) + "%",
        },
      ]}
    />
  );
}
