import { useState } from "react";
import { Button, Card, Flex, Input, Select, Statistic, Table, Tag } from "antd";
import type { Data, Seat } from "../overview/data";
import { Bars, sums } from "../shared/Charts";

export const amount = (n: number | null) =>
  n == null ? "—" : (n / 1e4).toFixed(2);
const color = (n: number) =>
  n > 0 ? "#d34444" : n < 0 ? "#128363" : undefined;

/** 同股多原因共用一行，右侧保留各事件的原始名次。 */
export function Board({
  data,
  day,
  open,
  onDay,
}: {
  data: Data;
  day: string;
  onDay: (v: string) => void;
  open: (code: string) => void;
}) {
  const [search, setSearch] = useState(""),
    [selected, select] = useState(""),
    [event, choose] = useState("");
  const stocks = data.stocks ?? [],
    rankings = data.rankings ?? [];
  const today = (data.seats ?? []).filter((r) => r.day === day);
  const nets = new Map<string, number>();
  for (const r of today) nets.set(r.symbol, (nets.get(r.symbol) ?? 0) + r.net);
  const known = stocks.filter((r) => r.change != null),
    up = known.filter((r) => r.change! > 0).length;
  const classified = stocks.filter((r) => r.industry);
  const visible = stocks.filter((r) =>
    [r.symbol, r.name, r.industry]
      .join(" ")
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  const stock = visible.find((r) => r.symbol === selected) ?? visible[0];
  const entries = rankings.filter((r) => r.symbol === stock?.symbol);
  const events = new Map(entries.map((r) => [r.event, r.reason]));
  const current = events.has(event) ? event : entries[0]?.event;
  const total = (field: keyof Pick<Seat, "net" | "buy" | "sell">) =>
    today.length ? amount(today.reduce((v, r) => v + r[field], 0)) : "—";
  const participants = new Set(rankings.map((r) => r.code).filter(Boolean));
  const labels = new Map(data.profiles?.map((r) => [r.code, r.label]));
  return (
    <>
      <Card size="small" title="上榜汇总" extra={day}>
        <div className="gl-stats">
          {Object.entries({
            上榜股票: stocks.length,
            可识别席位: participants.size,
            上涨占比: known.length
              ? Math.round((up / known.length) * 100) + "%"
              : "—",
            "买入（万）": total("buy"),
            "卖出（万）": total("sell"),
            "净额（万）": total("net"),
          }).map(([title, value]) => (
            <Statistic key={title} title={title} value={value} />
          ))}
        </div>
        <Flex wrap gap={6} style={{ marginTop: 12 }}>
          <Tag color="red">上涨 {up}</Tag>
          <Tag color="green">
            下跌 {known.filter((r) => r.change! < 0).length}
          </Tag>
          <Tag>平盘 {known.filter((r) => r.change === 0).length}</Tag>
          <Tag>涨跌未知 {stocks.length - known.length}</Tag>
          <Tag>
            净买席位记录 {today.filter((r) => r.net > 0).length} /{" "}
            {today.length}
          </Tag>
        </Flex>
        <p>
          情绪按有单日涨跌幅的上榜股票计算。金额仅汇总双侧可核验的单日榜记录，区间榜仅展示名次。
        </p>
      </Card>
      <div className="gl-dash">
        <Card
          size="small"
          title="热门板块 · 上榜股数"
          extra={`匹配 ${classified.length} / ${stocks.length}`}
        >
          {classified.length ? (
            <Bars
              points={sums(
                classified,
                (r) => r.industry!,
                () => 1,
              )
                .sort((a, b) => b.value - a.value)
                .slice(0, 5)}
              onPick={(p) => setSearch(p.label)}
            />
          ) : (
            "当日暂无匹配板块"
          )}
          <p>按六类池行业或涨停题材归类，点击筛选股票。</p>
        </Card>
        <Card size="small" title="席位交易情绪 · 近七个披露日">
          <Bars
            onPick={(p) => onDay(p.label)}
            unit="%"
            points={sums(
              data.seats ?? [],
              (r) => r.day,
              () => 1,
            )
              .sort((a, b) => a.label.localeCompare(b.label))
              .slice(-7)
              .map((p) => ({
                ...p,
                value:
                  (100 *
                    (data.seats ?? []).filter(
                      (r) => r.day === p.label && r.net > 0,
                    ).length) /
                  p.value,
              }))}
          />
          <p>净买记录占当日可核验席位记录的比例。</p>
        </Card>
      </div>
      <div className="gl-dash">
        <Card size="small" title="上榜股票" extra={visible.length + " 只"}>
          <Input
            allowClear
            placeholder="股票代码、名称或板块"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Table
            size="small"
            key={search}
            rowKey="symbol"
            dataSource={visible}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            scroll={{ x: 350 }}
            onRow={(r) => ({
              onClick: () => select(r.symbol),
              style: {
                cursor: "pointer",
                background:
                  r.symbol === stock?.symbol ? "#1677ff16" : undefined,
              },
            })}
            columns={[
              {
                title: "股票",
                render: (_, r) => (
                  <Button type="link" size="small">
                    {r.name} {r.symbol}
                  </Button>
                ),
              },
              { title: "板块", render: (_, r) => r.industry || "—" },
              {
                title: "涨跌幅",
                sorter: (a, b) =>
                  (a.change ?? -Infinity) - (b.change ?? -Infinity),
                render: (_, r) =>
                  r.change == null ? (
                    "—"
                  ) : (
                    <span style={{ color: color(r.change) }}>
                      {(r.change * 100).toFixed(2)}%
                    </span>
                  ),
              },
              {
                title: "净额（万）",
                align: "right",
                sorter: (a, b) =>
                  (nets.get(a.symbol) ?? -Infinity) -
                  (nets.get(b.symbol) ?? -Infinity),
                render: (_, r) => amount(nets.get(r.symbol) ?? null),
              },
            ]}
          />
        </Card>
        <Card
          size="small"
          title="个股买卖前五"
          extra={
            <b>
              {stock?.name} {stock?.symbol}
            </b>
          }
        >
          <Select
            aria-label="上榜原因"
            placeholder="暂无席位披露"
            style={{ width: "100%" }}
            value={current}
            options={Array.from(events, ([value, label]) => ({ value, label }))}
            onChange={choose}
          />
          <Table
            size="small"
            pagination={false}
            scroll={{ x: 410 }}
            rowKey={(r) => r.side + r.rank}
            dataSource={entries.filter((r) => r.event === current)}
            columns={[
              {
                title: "名次",
                width: 60,
                render: (_, r) => (
                  <Tag color={r.side === "buy" ? "red" : "green"}>
                    {(r.side === "buy" ? "买" : "卖") + r.rank}
                  </Tag>
                ),
              },
              {
                title: "营业部",
                render: (_, r) =>
                  r.code ? (
                    <a onClick={() => open(r.code!)}>
                      {labels.get(r.code)} {r.name || r.code}
                    </a>
                  ) : (
                    r.name || "未披露"
                  ),
              },
              {
                title: "买入（万）",
                align: "right",
                render: (_, r) => amount(r.buy),
              },
              {
                title: "卖出（万）",
                align: "right",
                render: (_, r) => amount(r.sell),
              },
            ]}
          />
          <p>点击有代码的席位查看近期交易。缺失金额以 — 显示。</p>
        </Card>
      </div>
    </>
  );
}
