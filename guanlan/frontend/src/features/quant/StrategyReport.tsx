import { Alert, Flex, Select, Statistic, Table, Tabs, Button, App } from "antd";
import { useState } from "react";
import { Performance, type PerformanceData } from "./Performance";
import { request } from "../../api";
type Order = {
  day: string;
  symbol: string;
  side: string;
  reason: string;
  qty: number;
  fee: number;
  price: number;
  status: string;
  days?: number;
  pnl?: number;
};
type Bar = [string, number | null, number | null, number | null, number | null];
type Position = {
  day: string;
  symbol: string;
  qty: number;
  amount: number;
  cost: number;
  sector: string;
  stale: boolean;
};
export type StrategyData = {
  day: string;
  picks: { symbol: string; sector: string; score: number }[];
  snapshot: string;
  selected: { name: string };
  bars: Record<string, Bar[]>;
  regimes: Record<string, { days: number; net: number }>;
  search: {
    params: Record<string, number>;
    net: number;
    filled: number;
    drawdown: number;
    sharpe: number;
  }[];
  metric: PerformanceData & {
    orders: Order[];
    actions: {
      day: string;
      symbol: string;
      type: string;
      amount: number;
      qty: number;
      pay: string;
    }[];
    positions: Position[];
    annual: number;
    beta: number;
    streak: number;
    payoff: number;
    turnover: number;
    win: number;
    excess: number;
    curve: { nav: number; benchmark: number; day: string }[];
  };
};
const pct = (n: number) => (n == null ? "—" : (100 * n).toFixed(2) + "%");
const num = (n: number) => (n == null ? "—" : n.toFixed(2));
/** 个股图只绘制冻结报告的持仓和订单日，不请求当前行情。 */
function Stock({ data }: { data: StrategyData }) {
  const keys = Object.keys(data.bars);
  const [key, setKey] = useState(keys[0]);
  if (!key) return <Alert message="没有订单" />;
  const bars = data.bars[key],
    orders = data.metric.orders.filter((x) => x.symbol === key);
  const high = Math.max(...bars.map((x) => x[2] ?? -Infinity)),
    low = Math.min(...bars.map((x) => x[3] ?? Infinity));
  const y = (n: number) => 200 - (160 * (n - low)) / (high - low || 1);
  const step = 900 / bars.length;
  return (
    <Flex vertical gap={10}>
      <Select
        showSearch
        style={{ width: 240 }}
        value={key}
        options={keys.map((value) => ({ value }))}
        onChange={setKey}
      />
      <span>持仓及订单日 · 可比价格 · 悬停查看日期和成交原因</span>
      <svg viewBox="0 0 920 235" role="img" aria-label="个股交易日线">
        {bars.map(([day, o, h, l, c], i) => {
          if (o == null || h == null || l == null || c == null) return null;
          const color = c >= o ? "#d44c46" : "#158568",
            x = 10 + step * (i + 0.5),
            w = Math.min(16, step * 0.75),
            order = orders.find((v) => v.day === day);
          return (
            <g key={day}>
              <title>
                {day +
                  " 开高低收 " +
                  [o, h, l, c].map(num).join(" ") +
                  (order
                    ? " " + order.side + " " + order.status + " " + order.reason
                    : "")}
              </title>
              <line x1={x} x2={x} y1={y(h)} y2={y(l)} stroke={color} />
              <rect
                x={x - w / 2}
                y={Math.min(y(o), y(c))}
                width={w}
                height={Math.max(1, Math.abs(y(o) - y(c)))}
                fill={color}
              />
              {order && order.qty > 0 && (
                <text
                  x={x}
                  y={order.side === "买入" ? y(l) + 16 : y(h) - 6}
                  fontSize="12"
                  textAnchor="middle"
                  fill={color}
                >
                  {order.side[0]}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <Orders rows={orders} />
    </Flex>
  );
}
function Orders({ rows }: { rows: Order[] }) {
  return (
    <Table
      size="small"
      rowKey={(r) => r.day + r.symbol + r.side}
      scroll={{ x: 950 }}
      dataSource={rows}
      columns={[
        { title: "日期", dataIndex: "day" },
        { title: "证券", dataIndex: "symbol" },
        { title: "方向", dataIndex: "side" },
        { title: "原因", dataIndex: "reason" },
        { title: "状态", dataIndex: "status" },
        ...(["qty", "price", "fee", "days", "pnl"] as const).map((k, i) => ({
          title: ["数量", "价格", "费用", "持有日", "已实现盈亏"][i],
          render: (_: unknown, r: Order) => num(r[k]!),
        })),
      ]}
    />
  );
}
function Holdings({ data }: { data: StrategyData }) {
  const [day, setDay] = useState(data.metric.curve.at(-1)?.day);
  const rows = data.metric.positions.filter((p) => p.day === day);
  const cash = data.metric.curve.find((x) => x.day === day)!.cash;
  const receivable =
    data.metric.curve.find((x) => x.day === day)?.receivable ?? 0;
  const total = cash + receivable + rows.reduce((s, x) => s + x.amount, 0);
  const sectors: Record<string, number> = {};
  for (const p of rows) sectors[p.sector] = (sectors[p.sector] ?? 0) + p.amount;
  return (
    <Flex gap={12} vertical>
      <Select
        value={day}
        options={data.metric.curve.map((r) => ({ value: r.day }))}
        onChange={setDay}
      />
      <span>
        现金 {num(cash)} · 应收股息 {num(receivable)} · 总资产 {num(total)} ·{" "}
        {Object.entries(sectors)
          .map(([s, v]) => s + " " + pct(v / total))
          .join(" · ")}
      </span>
      <Table
        size="small"
        rowKey="symbol"
        dataSource={rows}
        columns={[
          { title: "证券", dataIndex: "symbol" },
          { title: "行业", dataIndex: "sector" },
          { title: "数量", render: (_, r) => num(r.qty) },
          { title: "市值", render: (_, r) => num(r.amount) },
          { title: "成本", render: (_, r) => num(r.cost) },
          { title: "权重", render: (_, r) => pct(r.amount / total) },
          {
            title: "估值",
            render: (_, r) => (r.stale ? "沿用前收" : "当日收盘"),
          },
        ]}
      />
    </Flex>
  );
}
function Benchmark({ data }: { data: StrategyData }) {
  const rows = data.metric.curve as Array<{
    nav: number;
    benchmark: number;
    day: string;
  }>;
  const series = [
    rows.map((r) => r.nav - 1),
    rows.map((r) => r.benchmark - 1),
    rows.map((r) => r.nav - r.benchmark),
  ];
  const low = Math.min(0, ...series.flat()),
    high = Math.max(0, ...series.flat());
  return (
    <>
      <p>
        累计收益 · <span style={{ color: "#158568" }}>策略</span> /{" "}
        <span style={{ color: "#3876d1" }}>基准</span> /{" "}
        <span style={{ color: "#ca7328" }}>超额</span>　{pct(low)} ～{" "}
        {pct(high)}
      </p>
      <svg viewBox="0 0 900 170" role="img" aria-label="策略基准与超额收益">
        {series.map((values, i) => (
          <polyline
            key={i}
            fill="none"
            stroke={["#158568", "#3876d1", "#ca7328"][i]}
            strokeWidth="2"
            points={values
              .map((v, j) =>
                [
                  (j * 900) / Math.max(1, rows.length - 1),
                  160 - (150 * (v - low)) / (high - low || 1),
                ].join(","),
              )
              .join(" ")}
          />
        ))}
      </svg>
      <Flex justify="space-between">
        <span>{rows[0].day}</span>
        <span>{rows.at(-1)?.day}</span>
      </Flex>
    </>
  );
}
export function StrategyReport({
  data,
  id,
}: {
  data: StrategyData;
  id: number;
}) {
  const m = data.metric;
  const { message } = App.useApp();
  return (
    <Flex vertical gap={14}>
      <Alert
        message={
          (data.search.length ? "留出段 · " : "") +
          data.selected.name +
          " #" +
          id +
          " · 日线研究估算，按可比价格记账，无实际交收"
        }
      />
      <Flex gap={22} wrap>
        {[
          ["年化收益", pct(m.annual)],
          ["基准 Beta", num(m.beta)],
          ["最长连亏笔数", String(m.streak)],
          ["超额收益", pct(m.excess)],
          ["卖出胜率", pct(m.win)],
          ["盈亏比", num(m.payoff)],
          ["双边成交额 / 本金", pct(m.turnover)],
        ].map(([title, value]) => (
          <Statistic key={title} title={title} value={value} />
        ))}
      </Flex>
      <Tabs
        items={[
          {
            key: "perf",
            label: "绩效与风险",
            children: <Performance strategy data={m} version={id} />,
          },
          {
            key: "benchmark",
            label: "基准对照",
            children: <Benchmark data={data} />,
          },
          {
            key: "orders",
            label: "订单与拒单",
            children: <Orders rows={m.orders} />,
          },
          {
            key: "actions",
            label: "公司行动",
            children: (
              <Table
                size="small"
                dataSource={m.actions ?? []}
                rowKey={(r) => r.day + r.symbol}
                columns={[
                  { title: "日期", dataIndex: "day" },
                  { title: "证券", dataIndex: "symbol" },
                  { title: "事项", dataIndex: "type" },
                  { title: "股数变化", dataIndex: "qty" },
                  { title: "现金权益", render: (_, r) => num(r.amount) },
                  { title: "派付日", dataIndex: "pay" },
                ]}
              />
            ),
          },
          {
            key: "holding",
            label: "历史持仓",
            children: <Holdings data={data} />,
          },
          { key: "stock", label: "个股分析", children: <Stock data={data} /> },
          {
            key: "env",
            label: "市场环境",
            children: (
              <Table
                size="small"
                rowKey="label"
                pagination={false}
                title={() =>
                  "基准近 20 日涨跌幅 ±3% 分界，日波动率 1.5% 分界，两类分组分别统计"
                }
                dataSource={Object.entries(data.regimes).map(([label, v]) => ({
                  label,
                  ...v,
                }))}
                columns={[
                  { title: "环境", dataIndex: "label" },
                  { title: "天数", dataIndex: "days" },
                  { title: "区间内复合收益", render: (_, r) => pct(r.net) },
                ]}
              />
            ),
          },
          ...(data.search.length
            ? [
                {
                  key: "search",
                  label: "开发段参数排名",
                  children: (
                    <Table
                      rowKey={(r) => JSON.stringify(r.params)}
                      size="small"
                      dataSource={data.search}
                      columns={[
                        {
                          title: "参数",
                          render: (_, r) => JSON.stringify(r.params),
                        },
                        { title: "收益", render: (_, r) => pct(r.net) },
                        { title: "回撤", render: (_, r) => pct(r.drawdown) },
                        { title: "夏普", render: (_, r) => num(r.sharpe) },
                        { title: "买入", dataIndex: "filled" },
                      ]}
                    />
                  ),
                },
              ]
            : []),
          {
            key: "config",
            label: "执行配置",
            children: (
              <>
                <p style={{ overflowWrap: "anywhere" }}>
                  数据指纹 {data.snapshot}
                </p>
                <Button
                  onClick={() =>
                    request("quant/recipes", "POST", data.selected)
                      .then(() => message.success("已另存为新策略版本"))
                      .catch((e) => message.error(e.message))
                  }
                >
                  另存为策略版本
                </Button>
                <pre style={{ whiteSpace: "pre-wrap" }}>
                  {JSON.stringify(data.selected, null, 2)}
                </pre>
              </>
            ),
          },
        ]}
      />
    </Flex>
  );
}
