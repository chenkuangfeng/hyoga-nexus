import { Alert, Flex, Statistic, Table, Tabs, Typography } from "antd";
type Daily = {
  day: string;
  nav: number;
  cash: number;
  receivable?: number;
  change: number;
  drawdown: number;
  picked: number;
};
type Totals = {
  net: number | null;
  drawdown: number | null;
  fees: number;
  sharpe: number | null;
};
export type PerformanceData = Totals & {
  volatility: number | null;
  blocked: number;
  filled: number;
  stopped: string | null;
  curve: Daily[];
  trades: [string, string, string, number, number][];
  monthly: Record<string, number>;
  periods: { start: string; end?: string; days: number; depth: number }[];
  grid: (Totals & { topk: number; n_drop: number })[];
};
const pct = (n: number | null) =>
  n == null ? "—" : (100 * n).toFixed(2) + "%";
const amount = (n: number) =>
  n.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
/** 两条图共享日期轴。首尾标签和每日明细均取实际执行日。 */
export function Curve({ rows, field }: { rows: Daily[]; field: "nav" | "drawdown" }) {
  const values = rows.map((r) => r[field]),
    base = field === "nav" ? 1 : 0;
  const low = Math.min(base, ...values),
    high = Math.max(base, ...values),
    color = field === "nav" ? "#138778" : "#cc643c";
  const y = (n: number) => 108 - (96 * (n - low)) / (high - low || 1);
  const points = values
    .map((n, i) => [(i * 850) / Math.max(1, values.length - 1), y(n)].join(","))
    .join(" ");
  return (
    <section>
      <Flex justify="space-between">
        <strong>{field === "nav" ? "累计净值" : "峰值回撤"}</strong>
        <span>
          {field === "nav"
            ? low.toFixed(3) + " — " + high.toFixed(3)
            : pct(low)}
        </span>
      </Flex>
      <svg
        role="img"
        aria-label={field === "nav" ? "每日净值" : "每日回撤"}
        viewBox="0 0 850 116"
        width="100%"
        style={{ maxHeight: 165 }}
        preserveAspectRatio="none"
      >
        <line
          x1="0"
          x2="850"
          y1={y(base)}
          y2={y(base)}
          stroke="currentColor"
          opacity=".22"
          strokeDasharray="5 4"
        />
        <polygon
          points={"0," + y(base) + " " + points + " 850," + y(base)}
          fill={color}
          opacity=".1"
        />
        <polyline
          points={points}
          stroke={color}
          strokeWidth="2"
          fill="none"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <Flex justify="space-between">
        <small>{rows[0].day}</small>
        <small>{rows.at(-1)?.day}</small>
      </Flex>
    </section>
  );
}
/** 按 vn.py 区分逐日与成交记录，按 QuantStats 展示复利和回撤区间。 */
export function Performance({
  data: m,
  version,
  strategy = false,
}: {
  data: PerformanceData;
  version: number;
  strategy?: boolean;
}) {
  const years = [...new Set(Object.keys(m.monthly).map((d) => d.slice(0, 4)))];
  return (
    <Flex vertical gap={16}>
      <Typography.Text type="secondary">
        {strategy
          ? "策略 #" + version
          : "PortAnaRecord · 模型 #" + version + " · 每日换仓"}{" "}
        · 年化 252 日 · 无风险利率 0 · 期末持仓按市值计入
      </Typography.Text>
      {!m.filled && (
        <Alert
          type="warning"
          message="没有可确认的成交，请检查价格与交易状态覆盖。"
        />
      )}
      {m.stopped && (
        <Alert
          type="warning"
          message={m.stopped + " 收盘触发组合风控，后续只尝试卖出。"}
        />
      )}
      <Flex justify="space-between" wrap gap={12}>
        {[
          ["净收益", pct(m.net)],
          ["最大回撤", pct(m.drawdown)],
          ["夏普比率", m.sharpe?.toFixed(2) ?? "—"],
          ["年化波动", pct(m.volatility)],
          ["总费用", amount(m.fees)],
          ["受阻笔数", m.blocked],
        ].map(([title, value]) => (
          <Statistic key={title} title={title} value={value} />
        ))}
      </Flex>
      <Tabs
        items={[
          {
            key: "perf",
            label: "净值与回撤",
            children: (
              <>
                <Curve rows={m.curve} field="nav" />
                <Curve rows={m.curve} field="drawdown" />
              </>
            ),
          },
          {
            key: "month",
            label: "月度收益",
            children: (
              <Table
                size="small"
                rowKey={(v) => v}
                dataSource={years}
                scroll={{ x: 940 }}
                pagination={false}
                columns={[
                  { title: "年度", render: (_, y) => y },
                  {
                    title: "全年累计",
                    render: (_, y) =>
                      pct(
                        Object.entries(m.monthly)
                          .filter(([d]) => d.startsWith(y))
                          .reduce((v, [, r]) => v * (1 + r), 1) - 1,
                      ),
                  },
                  ...Array.from({ length: 12 }, (_, i) => ({
                    title: i + 1 + "月",
                    render: (_: unknown, y: string) => {
                      const v =
                        m.monthly[y + "-" + String(i + 1).padStart(2, "0")];
                      return v == null ? (
                        "—"
                      ) : (
                        <div
                          style={{
                            background: v >= 0 ? "#13877825" : "#cc643c25",
                            padding: 4,
                          }}
                        >
                          {pct(v)}
                        </div>
                      );
                    },
                  })),
                ]}
              />
            ),
          },
          {
            key: "depth",
            label: "回撤区间",
            children: (
              <Table
                size="small"
                rowKey="start"
                dataSource={m.periods}
                columns={[
                  { title: "开始", dataIndex: "start" },
                  { title: "恢复", render: (_, r) => r.end ?? "未恢复" },
                  { title: "水下交易日", dataIndex: "days" },
                  { title: "最深回撤", render: (_, r) => pct(r.depth) },
                ]}
              />
            ),
          },
          {
            key: "grid",
            label: "参数对比",
            children: (
              <Table
                size="small"
                rowKey={(r) => r.topk + "/" + r.n_drop}
                dataSource={m.grid}
                columns={[
                  { title: "topk", dataIndex: "topk" },
                  { title: "n_drop", dataIndex: "n_drop" },
                  { title: "净收益", render: (_, r) => pct(r.net) },
                  { title: "最大回撤", render: (_, r) => pct(r.drawdown) },
                  {
                    title: "夏普",
                    render: (_, r) => r.sharpe?.toFixed(2) ?? "—",
                  },
                  { title: "费用", render: (_, r) => amount(r.fees) },
                ]}
              />
            ),
          },
          {
            key: "daily",
            label: "每日结算",
            children: (
              <Table
                size="small"
                rowKey="day"
                dataSource={m.curve}
                columns={[
                  { title: "日期", dataIndex: "day" },
                  { title: "持仓数", dataIndex: "picked" },
                  { title: "现金", render: (_, r) => amount(r.cash) },
                  { title: "净值", render: (_, r) => r.nav.toFixed(4) },
                  { title: "当日收益", render: (_, r) => pct(r.change) },
                ]}
              />
            ),
          },
          {
            key: "trades",
            label: "成交明细",
            children: (
              <Table
                size="small"
                rowKey={(r) => r.slice(0, 3).join("-")}
                dataSource={m.trades}
                columns={[
                  { title: "日期", dataIndex: 0 },
                  { title: "证券", dataIndex: 1 },
                  { title: "方向", dataIndex: 2 },
                  { title: "金额", render: (_, r) => amount(r[3]) },
                  { title: "费用", render: (_, r) => amount(r[4]) },
                ]}
              />
            ),
          },
        ].filter((x) => !strategy || x.key !== "grid")}
      />
    </Flex>
  );
}
