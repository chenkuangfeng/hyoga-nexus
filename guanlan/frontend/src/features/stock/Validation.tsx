import { Card, Table, Tag } from "antd";
import type { StockOverview, Bar } from "../../types";
import {
  mean,
  fmt,
  analogs,
  horizons,
  outcome,
  type evaluate,
} from "./decision";
import { percent } from "../dragon/Performance";

type History = ReturnType<typeof evaluate>;
/** 按实际可验证的后续收盘数量独立统计各期限。 */
function Distribution({ bars, indices }: { bars: Bar[]; indices: number[] }) {
  return (
    <Table
      size="small"
      scroll={{ x: 560 }}
      pagination={false}
      rowKey="h"
      dataSource={horizons.map((h) => {
        const results = indices.flatMap((i) => outcome(bars, i, h) ?? []),
          g = results.map((x) => x.gain).sort((a, b) => a - b);
        return {
          h,
          n: g.length,
          positive: g.length
            ? percent(g.filter((x) => x > 0).length / g.length)
            : "—",
          avg: percent(mean(g)),
          range: g.length
            ? percent(g[0]) + " ~ " + percent(g[g.length - 1])
            : "—",
          dd: g.length ? percent(Math.min(...results.map((x) => x.dd))) : "—",
        };
      })}
      columns={[
        "后续期数",
        "样本",
        "上涨占比",
        "平均涨幅",
        "涨幅范围",
        "最差回撤",
      ].map((title, i) => ({
        title,
        dataIndex: ["h", "n", "positive", "avg", "range", "dd"][i],
      }))}
    />
  );
}
export function Validation({
  history,
  bars,
}: {
  history: History;
  bars: Bar[];
}) {
  const series = history.slice(0, 90).reverse();
  const prices = series.map((x) => x.price),
    lo = Math.min(...prices),
    hi = Math.max(...prices);
  const x = (i: number) => 10 + (680 * i) / Math.max(series.length - 1, 1);
  const valid = history.filter((r) => r.total != null);
  return (
    <Card title="历史验证 · 当前权重回算" size="small">
      <p>
        按本地日线收盘计算，未计复权与费用。历史仅用对应日期可用截面，不回填当前游资分。样本可能重叠，结果仅供研究。
      </p>
      {series.length > 1 && (
        <figure style={{ margin: 0 }}>
          <figcaption>
            {series[0].day} 至 {series.at(-1)?.day}　蓝线为收盘价（区间 {lo} 至{" "}
            {hi}），青点为综合分（0 至 100）
          </figcaption>
          <svg
            viewBox="0 0 700 140"
            role="img"
            aria-label="收盘价与规则分历史对比"
            style={{ width: "100%", maxHeight: 220 }}
          >
            <polyline
              fill="none"
              stroke="#4786ce"
              strokeWidth={2}
              points={series
                .map((r, i) =>
                  [
                    x(i),
                    hi === lo ? 70 : 130 - (120 * (r.price - lo)) / (hi - lo),
                  ].join(","),
                )
                .join(" ")}
            />
            {series.map(
              (r, i) =>
                r.total != null && (
                  <circle
                    key={r.day}
                    cx={x(i)}
                    cy={130 - r.total * 1.2}
                    fill="#0ba995"
                    r={3}
                  >
                    <title>
                      {r.day} · {fmt(r.total)} 分 · 收盘 {r.price}
                    </title>
                  </circle>
                ),
            )}
          </svg>
        </figure>
      )}
      <Table
        size="small"
        rowKey="day"
        dataSource={history}
        pagination={{ pageSize: 8 }}
        columns={[
          { title: "日期", dataIndex: "day" },
          { title: "收盘", dataIndex: "price" },
          { title: "规则分", render: (_, r) => fmt(r.total) },
          { title: "覆盖率", render: (_, r) => fmt(r.coverage) + "%" },
          {
            title: "后5期",
            render: (_, r) => percent(outcome(bars, r.i, 5)?.gain),
          },
        ]}
      />
      {[0, 40, 60, 80].map((v, i) => {
        const list = valid.filter(
          (r) => r.total! >= v && r.total! < [40, 60, 80, 101][i],
        );
        return (
          <details key={v}>
            <summary>
              {v} 至 {[40, 60, 80, 100][i]} 分 · {list.length} 条
            </summary>
            <Distribution bars={bars} indices={list.map((r) => r.i)} />
          </details>
        );
      })}
    </Card>
  );
}
export function Quant({ data }: { data: StockOverview }) {
  const b = data.daily.bars,
    a = analogs(b),
    s = data.research?.scores[0];
  const labels: Record<string, string> = {
    pe: "市盈率",
    pb: "市净率",
    roe: "净资产收益率",
    growth: "营收增长",
    flow: "主力净流入占比",
    volatility: "波动率",
    drawdown: "最大回撤",
  };
  return (
    <div className="stock-stack">
      <Card title="模型信号与策略命中 · 最近 100 次完成的任务" size="small">
        <Table
          size="small"
          scroll={{ x: 650 }}
          rowKey="id"
          dataSource={data.research?.signals ?? []}
          columns={[
            { title: "日期", dataIndex: "day" },
            {
              title: "来源",
              render: (_, r) =>
                r.rank ? "选股 #" + r.id : "模型 v" + r.version,
            },
            {
              title: "目标",
              render: (_, r) =>
                r.horizon ? r.target + " · " + r.horizon + " 期" : "—",
            },
            { title: "原始值", render: (_, r) => r.value.toPrecision(5) },
            {
              title: "排名 / 模型分位",
              render: (_, r) =>
                r.rank
                  ? "第 " + r.rank + " 名"
                  : fmt(r.percentile) + " / " + r.size + " 只",
            },
          ]}
        />
      </Card>
      <Card title={"因子截面 · " + (s?.day ?? "尚无已计算记录")} size="small">
        <small>
          同市场及同行业（{data.research?.industry ?? "暂无成分"}
          ）取当日已存截面，少于 30 只留空。分位按原始值升序。
        </small>
        {Object.entries(s?.factors ?? {}).map(([k, v]) => {
          const past = data.research!.scores.flatMap((x) => x.factors[k] ?? []);
          return (
            <p key={k}>
              <Tag>市场 {percent(data.research?.ranks?.[k]?.[0])}</Tag>
              <Tag>行业 {percent(data.research?.ranks?.[k]?.[1])}</Tag>
              {labels[k] ?? k}　{v?.toPrecision(4) ?? "—"}　
              <Tag>
                历史分位{" "}
                {v != null && past.length > 1
                  ? percent(
                      (past.filter((n) => n < v).length +
                        0.5 * (past.filter((n) => n === v).length - 1)) /
                        (past.length - 1),
                    )
                  : "—"}
              </Tag>
            </p>
          );
        })}
      </Card>
      <Card title="历史相似走势" size="small">
        <p>
          按 5 期动量、20 期均线偏离和高点回落的欧氏距离，取已有 20
          期后续行情的最近邻，最多 20 例。收盘价未复权，样本可重叠。
        </p>
        <Distribution bars={b} indices={a.map((x) => x.i)} />
        <details>
          <summary>查看相似日期</summary>
          {a.map((x) => (
            <p key={x.day}>
              {x.day}　距离 {x.distance.toFixed(4)}　后 5 期{" "}
              {percent(outcome(b, x.i, 5)?.gain)}
            </p>
          ))}
        </details>
      </Card>
    </div>
  );
}
