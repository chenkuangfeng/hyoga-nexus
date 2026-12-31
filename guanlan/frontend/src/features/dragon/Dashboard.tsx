import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Flex,
  Input,
  Segmented,
  Select,
  Statistic,
  Table,
  Tag,
} from "antd";
import { usePanel, type Seat } from "../overview/data";
import { Bars, sums } from "../shared/Charts";

/** 交易日窗口直接读取披露，独立于历史研究发布是否成功。 */
export function Dashboard({
  market,
  day,
  profile,
  onDay,
}: {
  market: string;
  day: string;
  profile: boolean;
  onDay: (day: string) => void;
}) {
  const [window, setWindow] = useState(20),
    [code, setCode] = useState<string>(),
    [side, setSide] = useState("全部"),
    [rows, setRows] = useState<Seat[]>(),
    [search, setSearch] = useState("");
  const query = usePanel("seats", market, day, window, true);
  const data = query.data;
  const all = data?.seats ?? [];
  const [event, setEvent] = useState<string>();
  const rankings = data?.rankings ?? [];
  const events = new Map(rankings.map((r) => [r.event, r.symbol + " · " + r.reason]));
  const selected = event && events.has(event) ? event : rankings[0]?.event;
  const amount = (v: number | null) => v == null ? "未披露" : (v / 10000).toFixed(2);
  const listed = all.filter(
    (x) =>
      x.code &&
      (!search || [x.name, x.label, x.code].join(" ").includes(search)),
  );
  const leaders = sums(
    listed,
    (r) => r.code!,
    () => 1,
  );
  const current =
    leaders.find((x) => x.label === code)?.label ?? leaders[0]?.label;
  const matches = profile
    ? listed.filter((r) => r.code === current)
    : all.filter((r) => r.day === (day || data?.latest));
  const sampled = matches.filter((r) => r.streak != null);
  const common = new Set(
    matches.filter((r) => r.net > 0).map((r) => r.day + r.symbol),
  );
  const partners = all.filter(
    (r) =>
      r.code && r.code !== current && r.net > 0 && common.has(r.day + r.symbol),
  );
  const visible = matches.filter(
    (r) => side === "全部" || (side === "净买" ? r.net > 0 : r.net < 0),
  );
  const names = new Map(listed.map((r) => [r.code, r.name]));
  const stocks = sums(
    matches,
    (r) => r.symbol,
    (r) => r.net / 1e4,
  );
  const chart = (label: string, pick: (s: Seat) => string, items = matches) => (
    <Card size="small" title={label}>
      <Bars
        signed
        unit=" 万"
        points={sums(items, pick, (r) => r.net / 1e4)
          .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
          .slice(0, 7)}
        onPick={(p) => setRows(items.filter((r) => pick(r) === p.label))}
      />
    </Card>
  );
  const table = (items: Seat[]) => (
    <Table<Seat>
      size="small"
      scroll={{ x: 640 }}
      rowKey={(r) => r.day + r.symbol + r.name + r.code}
      pagination={{ pageSize: 8 }}
      dataSource={[...items].reverse()}
      columns={[
        {
          title: "日期",
          render: (_, r) => (
            <Button size="small" type="link" onClick={() => onDay(r.day)}>
              {r.day}
            </Button>
          ),
        },
        {
          title: "证券",
          render: (_, r) => <a href={"#/market/" + r.symbol}>{r.symbol}</a>,
        },
        { title: "营业部", render: (_, r) => r.name + " " + (r.label ?? "") },
        { title: "净额（万）", render: (_, r) => (r.net / 1e4).toFixed(2) },
        { title: "原因", render: (_, r) => r.reasons.join("、") },
      ]}
    />
  );
  return (
    <Flex vertical gap={12}>
      <Flex align="center" wrap gap={12}>
        <Tag>
          {profile
            ? data?.start + " 至 " + data?.day
            : day || data?.latest || "无披露"}
        </Tag>
        <Segmented
          value={window}
          onChange={setWindow}
          options={[5, 20, 60, 120, 250].map((value) => ({
            label: value + " 日",
            value,
          }))}
        />
        {profile && (
          <>
            <Input.Search
              placeholder="搜索席位、别名或代码"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ width: 230 }}
            />
            <Select
              style={{ width: 330, maxWidth: "100%" }}
              placeholder="活跃席位"
              value={current}
              onChange={setCode}
              options={leaders.map((x) => ({
                value: x.label,
                label:
                  names.get(x.label) +
                  " · " +
                  x.label +
                  " · " +
                  x.value +
                  " 次",
              }))}
            />
          </>
        )}
      </Flex>
      {query.error && (
        <Alert
          message={query.error.message}
          action={<Button onClick={() => query.refetch()}>重试</Button>}
        />
      )}
      {data?.latest && data.latest !== data.latest_trade && (
        <Alert
          type="info"
          message={
            "窗口内最后披露 " + data.latest + " · 最近开市 " + data.latest_trade
          }
        />
      )}
      {!profile && (
        <Card size="small" title="个股买卖前五" extra={day || data?.latest}>
          <Select
            showSearch
            optionFilterProp="label"
            aria-label="选择股票和上榜原因"
            placeholder="按股票代码或上榜原因搜索"
            style={{ width: "100%", marginBottom: 12 }}
            value={selected}
            options={Array.from(events, ([value, label]) => ({ value, label }))}
            onChange={setEvent}
          />
          <Table
            size="small"
            pagination={false}
            scroll={{ x: 600 }}
            rowKey={(r) => r.side + r.rank}
            dataSource={rankings.filter((r) => r.event === selected)}
            locale={{ emptyText: "当日暂无匹配的席位披露" }}
            columns={[
              { title: "名次", render: (_, r) => (r.side === "buy" ? "买" : "卖") + r.rank },
              { title: "营业部", render: (_, r) => r.name || "未披露" },
              { title: "买入（万）", align: "right", render: (_, r) => amount(r.buy) },
              { title: "卖出（万）", align: "right", render: (_, r) => amount(r.sell) },
            ]}
          />
          <p>仅列出实际披露名次。下方净额统计只含买卖金额均可核验的单日榜席位。</p>
        </Card>
      )}
      <Card
        size="small"
        loading={query.isLoading}
        title={
          profile ? (matches[0]?.name ?? "席位概览") : "单日榜 · 可核验披露"
        }
      >
        <div className="gl-stats">
          {Object.entries({
            涉及股票: stocks.length,
            披露数: matches.length,
            "买入（万）": matches.reduce((n, r) => n + r.buy, 0) / 1e4,
            "卖出（万）": matches.reduce((n, r) => n + r.sell, 0) / 1e4,
            "净额（万）": matches.reduce((n, r) => n + r.net, 0) / 1e4,
            机构披露: matches.filter((r) => r.name.includes("机构专用")).length,
          }).map(([title, v]) => (
            <Statistic
              key={title}
              title={title}
              value={matches.length ? Number(v.toFixed(2)) : "—"}
            />
          ))}
        </div>
      </Card>
      <div className="gl-dash">
        <Card title="近期净额（万元）" size="small">
          <Bars
            signed
            points={sums(
              profile ? matches : all,
              (r) => r.day,
              (r) => r.net / 1e4,
            )
              .sort((a, b) => a.label.localeCompare(b.label))
              .slice(-7)}
            onPick={(p) =>
              setRows(
                (profile ? matches : all).filter((r) => r.day === p.label),
              )
            }
          />
        </Card>
        {chart("个股资金博弈", (r) => r.symbol)}
        {profile
          ? chart("近期参与原因 · 首项", (r) => r.reasons[0] || "其他")
          : chart(
              "活跃营业部",
              (r) => r.name,
              matches.filter((r) => !!r.code),
            )}
        <Card size="small" title="上榜原因 · 按股票去重">
          <Bars
            points={[...new Set(matches.flatMap((r) => r.reasons))]
              .map((label) => ({
                label,
                value: new Set(
                  matches
                    .filter((r) => r.reasons.includes(label))
                    .map((r) => r.symbol),
                ).size,
              }))
              .sort((a, b) => b.value - a.value)
              .slice(0, 7)}
            onPick={(p) =>
              setRows(matches.filter((r) => r.reasons.includes(p.label)))
            }
          />
        </Card>
      </div>
      {profile && (
        <>
          <Card size="small" title="交易风格 · 涨停样本" extra={current}>
            <Flex wrap gap={10}>
              {Object.entries({
                首板: sampled.filter((x) => x.streak === 1).length,
                接力: sampled.filter((x) => x.streak! > 1).length,
                "高换手 ≥20%": sampled.filter(
                  (x) => x.turnover != null && x.turnover >= 0.2,
                ).length,
                流通市值低于50亿: sampled.filter(
                  (x) => x.cap != null && x.cap < 5e9,
                ).length,
              }).map(([title, n]) => (
                <Tag key={title}>
                  {title}　{sampled.length ? n + " 次" : "样本不足"}
                </Tag>
              ))}
            </Flex>
            <p>
              窗口内有涨停池记录的交易日 {data?.pool_days ?? 0} 天，当前席位匹配 {sampled.length} 条。含净买和净卖，未知字段不计次，标签可重叠。
            </p>
          </Card>
          <div className="gl-dash">
            {chart("共买席位 · 同日同股", (r) => r.name, partners)}
            {chart(
              "题材偏好 · 净额",
              (r) => r.theme || "未分类",
              matches.filter((r) => !!r.theme),
            )}
          </div>
        </>
      )}
      <Card
        title="最近参与记录"
        size="small"
        extra={
          <Segmented
            options={["全部", "净买", "净卖"]}
            value={side}
            onChange={setSide}
          />
        }
      >
        {table(visible)}
      </Card>
      <Drawer
        width={850}
        open={!!rows}
        title="席位披露明细"
        onClose={() => setRows(undefined)}
      >
        {table(rows ?? [])}
      </Drawer>
    </Flex>
  );
}
