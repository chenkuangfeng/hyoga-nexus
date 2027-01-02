import {
  Alert,
  Button,
  Card,
  Flex,
  Select,
  Statistic,
  Table,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";
import { usePanel, type RecordSeat } from "../overview/data";
import { BoardEvidence } from "./BoardEvidence";
import { percent } from "./Performance";

export const amount = (v: number | null) =>
  v == null ? "—" : (v / 10000).toFixed(2);
const direction = (v: number | null) =>
  v == null ? "金额不全" : v > 0 ? "净买" : v < 0 ? "净卖" : "持平";
const stock = (r: RecordSeat) =>
  [r.stock_name || "名称缺失", r.symbol].filter(Boolean).join(" ");

/** 以每只股票最后一次可核验净买为观察起点，仅跟踪同代码、同证券的后续单日榜。 */
function follow(rows: RecordSeat[], entry: RecordSeat) {
  const later = rows
    .filter(
      (r) =>
        r.code === entry.code && r.symbol === entry.symbol && r.day > entry.day,
    )
    .sort((a, b) => b.day.localeCompare(a.day));
  const known = later.filter((r) => r.net != null);
  const last = known[0];
  const status = last
    ? "后续" + direction(last.net)
    : later.length
      ? "后续金额不全"
      : "暂无后续披露";
  const net = known.length ? known.reduce((n, r) => n + r.net!, 0) : null;
  const tip = !last
    ? "缺少后续可核验记录，无法判断是否离场。"
    : last.net! < 0
      ? "最近一次可核验披露为净卖，存在减仓迹象。建议核对卖出金额和后续上榜记录，无法确认清仓。"
      : last.net! > 0
        ? "后续仍有净买披露。建议对照成交与其他席位方向，无法确定目前持仓。"
        : "最近一次可核验披露买卖持平，仍需观察后续方向。";
  return { status, net, tip, last, later };
}

/** 每股展示最近一次净买，保留更早的参与记录供下钻。 */
export function RecentBuys({
  history,
  open,
}: {
  history: RecordSeat[];
  open: (row: RecordSeat) => void;
}) {
  const latest = new Map<string, RecordSeat>();
  for (const r of history)
    if (
      (r.net ?? 0) > 0 &&
      (!latest.has(r.symbol) || latest.get(r.symbol)!.day < r.day)
    )
      latest.set(r.symbol, r);
  const rows = [...latest.values()].sort(
    (a, b) => b.day.localeCompare(a.day) || (b.net ?? 0) - (a.net ?? 0),
  );
  return (
    <Card size="small" title="最近净买股票" extra="每股最近一次 · 万元">
      <Table<RecordSeat>
        rowKey="symbol"
        size="small"
        scroll={{ x: 610 }}
        pagination={{ pageSize: 5, hideOnSinglePage: true }}
        dataSource={rows}
        locale={{ emptyText: "窗口内暂无可核验净买" }}
        onRow={(r) => ({
          onClick: () => open(r),
          style: { cursor: "pointer" },
        })}
        columns={[
          {
            title: "股票",
            render: (_, r) => (
              <Button type="link" style={{ padding: 0 }}>
                {stock(r)}
              </Button>
            ),
          },
          { title: "净买日", dataIndex: "day" },
          { title: "净买额", render: (_, r) => amount(r.net) },
          { title: "题材", render: (_, r) => r.theme || "—" },
          {
            title: "席位后续动向",
            render: (_, r) => {
              const f = follow(history, r);
              return (
                <Tag
                  color={
                    f.last?.net != null && f.last.net < 0 ? "orange" : "default"
                  }
                >
                  {f.status}
                </Tag>
              );
            },
          },
        ]}
      />
    </Card>
  );
}

/** 单日可核验金额与分原因原始排名分开展示。切换日期只改变截面，不改变追踪起点。 */
export function StockEvidence({
  entry,
  history,
  market,
  end,
}: {
  entry: RecordSeat;
  history: RecordSeat[];
  market: string;
  end: string;
}) {
  const [day, setDay] = useState(entry.day);
  const query = usePanel("seats", market, day, 1, true);
  const data = query.data;
  const symbol = entry.symbol;
  const timeline = history
    .filter((r) => r.code === entry.code && r.symbol === symbol)
    .sort((a, b) => b.day.localeCompare(a.day));
  const track = follow(timeline, entry);
  const facts = (data?.seats ?? []).filter((r) => r.symbol === symbol);
  const ranks = (data?.rankings ?? []).filter((r) => r.symbol === symbol);
  const buy = facts.reduce((s, r) => s + r.buy, 0),
    sell = facts.reduce((s, r) => s + r.sell, 0);
  const concentration =
    buy > 0 ? Math.max(...facts.map((r) => r.buy)) / buy : null;
  const summary = !facts.length
    ? "可核验样本不足"
    : buy > sell
      ? "披露净流入"
      : buy < sell
        ? "披露净流出"
        : "买卖持平";
  const name = data?.stocks?.find((s) => s.symbol === symbol)?.name;
  return (
    <Card
      className="stock-evidence"
      title={
        "席位与资金结构 · " + (name || entry.stock_name || "名称缺失") + " " + symbol
      }
    >
      <Flex vertical gap={14}>
        <Alert
          type={
            track.last?.net != null && track.last.net < 0 ? "warning" : "info"
          }
          message={entry.name + " · " + track.status}
          description={
            <>
              {entry.day} 至 {end}，起点之后可核验净额合计 {amount(track.net)}{" "}
              万元。{track.tip}
            </>
          }
        />
        <Card size="small" title="该席位参与轨迹 · 万元">
          <Table<RecordSeat>
            rowKey="day"
            dataSource={timeline}
            size="small"
            pagination={{ pageSize: 4, hideOnSinglePage: true }}
            scroll={{ x: 490 }}
            columns={[
              {
                title: "日期",
                render: (_, r) => (
                  <Button type="link" onClick={() => setDay(r.day)}>
                    {r.day}
                  </Button>
                ),
              },
              { title: "方向", render: (_, r) => direction(r.net) },
              { title: "买入", render: (_, r) => amount(r.buy) },
              { title: "卖出", render: (_, r) => amount(r.sell) },
              { title: "净额", render: (_, r) => amount(r.net) },
            ]}
          />
        </Card>
        <Flex gap={12} align="center" wrap>
          <strong>量化分析</strong>
          <Select
            aria-label="披露日"
            value={day}
            onChange={setDay}
            options={timeline.map((r) => ({ value: r.day }))}
          />
          <Tag>{summary}</Tag>
        </Flex>
        <BoardEvidence symbol={symbol} day={day} />
        {query.error ? (
          <Alert
            type="error"
            message="席位数据读取失败"
            action={<Button onClick={() => query.refetch()}>重试</Button>}
          />
        ) : (
          <Card size="small" loading={query.isLoading}>
            <div className="gl-stats">
              <Statistic
                title="披露净额（万）"
                value={amount(facts.length ? buy - sell : null)}
              />
              <Statistic
                title="净买席位"
                value={
                  facts.length ? facts.filter((r) => r.net > 0).length : "—"
                }
              />
              <Statistic
                title="净卖席位"
                value={
                  facts.length ? facts.filter((r) => r.net < 0).length : "—"
                }
              />
              <Statistic
                title="最大席位买入占比"
                value={percent(concentration)}
              />
            </div>
            <Typography.Paragraph>
              研究建议 ·{" "}
              {!facts.length
                ? "先补齐单日榜双侧金额。"
                : concentration != null && concentration >= 0.5
                  ? "单一席位买入占比达到一半，重点检查后续卖榜与其他席位承接。"
                  : buy < sell
                    ? "卖出金额占优，重点观察后续净卖是否持续。"
                    : "对照后续净买是否持续、题材与共买席位是否同步。"}{" "}
              仅统计单日榜可核验且无冲突的去重记录，买入占比以这些记录的买入总额为分母，不代表全市场资金。
            </Typography.Paragraph>
            {(["buy", "sell"] as const).map((side) => (
              <Table
                key={side}
                size="small"
                pagination={false}
                title={() => (
                  <strong>
                    {side === "buy" ? "买入席位" : "卖出席位"} ·
                    原始披露（万元）
                  </strong>
                )}
                scroll={{ x: 630 }}
                rowKey={(r) => [r.event, r.side, r.rank].join("-")}
                dataSource={ranks.filter((r) => r.side === side)}
                columns={[
                  { title: "排名", dataIndex: "rank" },
                  {
                    title: "营业部",
                    render: (_, r) => (
                      <>
                        {r.code && r.code === entry.code && (
                          <Tag color="blue">当前席位</Tag>
                        )}
                        {r.name?.includes("机构专用") && <Tag>机构</Tag>}
                        {r.name?.includes("量化") && <Tag>名称含量化</Tag>}
                        {r.name || "未披露"}
                      </>
                    ),
                  },
                  { title: "买入", render: (_, r) => amount(r.buy) },
                  { title: "卖出", render: (_, r) => amount(r.sell) },
                  {
                    title: "原因",
                    render: (_, r) => (
                      <>
                        {r.interval && <Tag>区间榜</Tag>}
                        {r.reason}
                      </>
                    ),
                  },
                ]}
              />
            ))}
          </Card>
        )}
      </Flex>
    </Card>
  );
}
