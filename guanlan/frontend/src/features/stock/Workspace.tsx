import { display } from "../../pages/trend";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  InputNumber,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  type TabsProps,
} from "antd";
import { PriceChart, TrendPanel } from "../../pages/TrendPanel";
import type { StockOverview } from "../../types";
import { usePanel, type RecordSeat } from "../overview/data";
import { StockEvidence, amount } from "../dragon/StockEvidence";
import { percent } from "../dragon/Performance";
import { origins, visitProfile } from "./origin";
import {
  evaluate,
  dimensions,
  fmt,
  scenes,
  seatLabels,
  seatStudy,
  seatWeights,
  mean,
} from "./decision";
import { Quant, Validation } from "./Validation";
import "./workspace.css";

const names = [
  "决策总览",
  "行情技术",
  "游资龙虎榜",
  "资金流向",
  "量化分析",
  "财务估值",
  "市场情绪",
  "综合评分",
  "AI投研",
  "资讯公告",
];
const ai = (
  <Alert
    message="AI 投研 · 预留"
    description="尚未接入智能体，不生成观点，不参与评分。"
  />
);
const state = (n?: number | null) =>
  n == null
    ? "数据不足"
    : n >= 80
      ? "优先研究"
      : n >= 65
        ? "等待确认"
        : n >= 50
          ? "保持观察"
          : n >= 35
            ? "风险偏高"
            : "暂不参与";
/** 所有入口复用一个个股工作台，席位追踪可以回看历史，行情始终标明实际日期。 */
export function Workspace({
  data,
  color,
  panels,
}: {
  data: StockOverview;
  color: string;
  panels: NonNullable<TabsProps["items"]>;
}) {
  const { symbol, market, name } = data.item,
    b = data.daily.bars,
    s = data.daily.summary,
    origin = origins.get(symbol);
  const [tab, go] = useState("决策总览"),
    [scene, change] = useState("短线"),
    [weights, set] = useState(scenes.短线),
    [focus, choose] = useState<string>();
  const enabled = ["SH", "SZ", "BJ"].includes(market);
  const seats = usePanel(
    "profiles",
    market,
    origin?.end ?? "",
    origin?.window ?? 60,
    enabled,
  );
  const mood = usePanel(
    "market",
    market,
    s.latest_day ?? "",
    60,
    enabled && !!s.latest_day,
  );
  const rows: RecordSeat[] = [
    ...(seats.data?.seats ?? []),
    ...(seats.data?.partial ?? []),
  ]
    .filter((r) => r.symbol === symbol)
    .sort((a, b) => b.day.localeCompare(a.day));
  const id = (r: RecordSeat) => [r.day, r.code, r.name].join("/");
  const entry = focus
    ? rows.find((r) => id(r) === focus)
    : origin
      ? rows.find((r) => r.day === origin.day && r.code === origin.code)
      : (rows.find((r) => r.code && (r.net ?? 0) > 0) ?? rows[0]);
  const tracked = rows.filter((r) => r.code && r.code === entry?.code);
  const direction = Math.sign(tracked[0]?.net ?? 0);
  const streak = tracked.findIndex((r) => Math.sign(r.net ?? 0) !== direction);
  const hot = seatStudy(entry, rows, seats.data ?? undefined, b);
  const recent = b.slice(0, 5).some((x) => x.day === entry?.day);
  const history = evaluate(
    data,
    weights,
    mood.data ?? undefined,
    recent && seats.data?.day === s.latest_day ? hot?.total : null,
  );
  const current = history[0],
    score = current?.total,
    prev = history[1]?.total,
    t = current?.tech;
  const ref = b.slice(1, 21),
    low = ref.length === 20 ? Math.min(...ref.map((x) => x.low)) : null,
    high = ref.length === 20 ? Math.max(...ref.map((x) => x.high)) : null;
  const volumes = b.slice(1, 6).flatMap((x) => x.volume ?? []);
  const avg = volumes.length === 5 ? mean(volumes) : null;
  const signal = data.research?.signals[0];
  const industry =
    mood.data?.hot?.find((x) => x.security_id === symbol)?.industry ??
    (data.research?.scores[0]?.day === s.latest_day
      ? data.research?.industry
      : null) ??
    seats.data?.stocks?.find((x) => x.symbol === symbol)?.industry;
  const peers = usePanel(
    "members",
    market,
    s.latest_day ?? "",
    1,
    !!industry && tab === "市场情绪",
    industry ?? "",
  );
  const nested = (...labels: string[]) => (
    <Tabs items={panels.filter((x) => labels.includes(x.key))} />
  );
  const panel = (key: string) => panels.find((x) => x.key === key)?.children;
  const jump = (index: number) => go(names[index]);
  const profile = (r: RecordSeat) =>
    visitProfile({
      day: r.day,
      market,
      code: r.code,
      end: seats.data?.day ?? "",
      window: origin?.window ?? 60,
      search: "",
      mode: "全部席位",
      side: "全部",
    });
  const fact = entry && (
    <>
      <strong>{entry.label || entry.name}</strong> · {entry.day} 净额{" "}
      {amount(entry.net)} 万元
      <p>
        {hot?.later
          ? hot.later.day +
            (hot.later.net! < 0
              ? " 后续净卖，有减仓迹象，无法确认清仓。"
              : hot.later.net! > 0
                ? " 后续净买，持仓未知。"
                : " 后续持平。")
          : "暂无后续可核验披露，无法判断是否离场。"}
      </p>
    </>
  );
  const overview = (
    <div className="stock-stack">
      <div className="stock-hero">
        <div>
          <small>规则综合分　V3</small>
          <div>
            <b>{fmt(score)}</b>　{state(score)}
          </div>
          覆盖 {fmt(current?.coverage)}%　较上期{" "}
          {score != null && prev != null ? fmt(score - prev) : "—"}
        </div>
        <div className="stock-bars">
          {dimensions.map((k, i) => (
            <button key={k} onClick={() => jump([1, 2, 3, 4, 6, 5, 5, 7][i])}>
              {k === "风险" ? "风险防御" : k}{" "}
              <strong>{fmt(current?.values[i])}</strong>
              <i>
                <span style={{ width: (current?.values[i] ?? 0) + "%" }} />
              </i>
            </button>
          ))}
        </div>
      </div>
      <div className="stock-grid">
        <div>
          <PriceChart data={data} events={rows.map((r) => r.day)} />
          {!!rows.length && <small>● 橙点为龙虎榜披露日</small>}
        </div>
        <div className="stock-stack">
          <Card
            size="small"
            title="观察条件与风险"
            extra={
              <Button type="link" onClick={() => jump(7)}>
                评分依据
              </Button>
            }
          >
            {t ? (
              <>
                <p>
                  收盘{b[0].closing >= t.m20 ? "高于或等于" : "低于"} 20 期均线{" "}
                  {t.m20.toFixed(2)}，5 期动量 {percent(t.momentum)}。
                </p>
                <p>距 20 期最高收盘回落 {percent(t.drawdown)}。</p>
              </>
            ) : (
              "不足 20 期有效日线"
            )}
            {high != null && low != null && (
              <p>
                前 20 期区间 {low.toFixed(2)} — {high.toFixed(2)}。
                {b[0].closing > high
                  ? "收盘突破前高，关注能否维持。"
                  : b[0].closing < low
                    ? "收盘跌破前低，区间支撑失效。"
                    : "关注放量突破前高或跌破前低。"}
              </p>
            )}
            {score == null && (
              <small>需技术分且权重覆盖至少 70%。缺失项不按 0 分处理。</small>
            )}
          </Card>
          <Card
            size="small"
            title={"个股游资分　" + fmt(hot?.total)}
            extra={
              <Button type="link" onClick={() => jump(2)}>
                席位追踪
              </Button>
            }
          >
            {fact ?? "暂无可核验记录"}
          </Card>
          <Card
            size="small"
            title="量化信号"
            extra={
              <Button type="link" onClick={() => jump(4)}>
                历史验证
              </Button>
            }
          >
            {signal
              ? signal.day +
                " · " +
                (signal.rank
                  ? "选股第 " + signal.rank + " 名"
                  : "模型 v" +
                    signal.version +
                    " · 分位 " +
                    fmt(signal.percentile))
              : "暂无已发布模型信号或选股命中"}
          </Card>
          {ai}
        </div>
      </div>
    </div>
  );
  const turnover = b.find((x) => x.day === entry?.day)?.amount;
  const dragon = (
    <div className="stock-stack">
      {entry ? (
        <>
          <Card
            size="small"
            title={
              "个股游资分　" +
              fmt(hot?.total) +
              "　覆盖 " +
              fmt(hot?.coverage) +
              "%"
            }
            extra={
              entry.code && (
                <Button onClick={() => profile(entry)}>查看席位资料</Button>
              )
            }
          >
            <Select
              style={{ width: "100%" }}
              aria-label="追踪起点"
              value={id(entry)}
              options={rows.map((r) => ({
                value: id(r),
                label:
                  r.day +
                  " · " +
                  (r.label || r.name) +
                  " · " +
                  amount(r.net) +
                  " 万元",
              }))}
              onChange={choose}
            />
            <div>{fact}</div>
            {!!direction && (
              <Tag>
                最近连续 {streak < 0 ? tracked.length : streak} 次披露
                {direction > 0 ? "净买" : "净卖"}
              </Tag>
            )}
            净额占当日成交{" "}
            {turnover && entry.net != null
              ? percent(entry.net / turnover)
              : "—"}
            　主题 {entry.theme || "—"}　截至 {seats.data?.day}
            <p>
              {seatLabels.map((k, i) => (
                <Tag key={k}>
                  {k} {fmt(hot?.values[i])} · 权重 {seatWeights[i]}
                </Tag>
              ))}
            </p>
            <small>
              席位 5 期样本 {hot?.history ?? 0}，同股历史净买可验证样本{" "}
              {hot?.samples ?? 0}。只在近 5
              期披露且研究截止日与行情日一致时纳入综合分。
            </small>
          </Card>
          <StockEvidence
            key={id(entry)}
            entry={entry}
            history={rows}
            market={market}
            end={seats.data!.day}
          />
        </>
      ) : (
        <Empty
          description={seats.isFetching ? "读取席位中" : "暂无对应席位记录"}
        />
      )}
      {panel("龙虎榜")}
    </div>
  );
  const sentiment = (
    <div className="stock-stack">
      <Card size="small" title={"市场涨跌分布 · " + (mood.data?.day ?? "—")}>
        <Table
          size="small"
          rowKey={(r) => r.stamp + r.universe_id}
          dataSource={[...(mood.data?.breadth ?? [])].sort((a, b) =>
            b.stamp.localeCompare(a.stamp),
          )}
          columns={["日期", "范围", "上涨", "下跌", "涨停", "跌停"].map(
            (title, i) => ({
              title,
              dataIndex: [
                "stamp",
                "universe_id",
                "up",
                "down",
                "limit_up",
                "limit_down",
              ][i],
            }),
          )}
        />
      </Card>
      <Card
        size="small"
        title={
          "人气排名 " +
          (data.heat?.popularity?.rank ?? "—") +
          " · " +
          (data.heat?.theme_day ?? "暂无题材日期")
        }
      >
        {data.heat?.concepts.map((c) => (
          <Tag key={c.name}>
            {c.name} · {c.rank ?? "—"} 名
          </Tag>
        ))}
        <p>
          行业 {industry ?? "未识别"}　同业涨幅均值{" "}
          {fmt(
            mean(
              (peers.data?.members ?? []).flatMap((r) => r.change_pct ?? []),
            ),
          )}
          %
        </p>
        <Table
          size="small"
          rowKey="subject"
          dataSource={mood.data?.boards ?? []}
          columns={[
            { title: "行业", dataIndex: "subject" },
            {
              title: "涨跌幅",
              dataIndex: "change_pct",
              defaultSortOrder: "descend",
              sorter: (a, b) => a.change_pct - b.change_pct,
            },
          ]}
        />
      </Card>
    </div>
  );
  const scoring = (
    <div className="stock-stack">
      <Card
        size="small"
        title={"V3 · " + scene + " · " + state(score)}
        extra={<Button onClick={() => set(scenes[scene])}>恢复权重</Button>}
      >
        <p>
          技术分必需，按可用权重归一。风险防御分越高表示回撤较小或风险截面表现较好。调整仅影响本页。
        </p>
        <Table
          size="small"
          rowKey={(k) => k}
          pagination={false}
          dataSource={dimensions}
          columns={[
            { title: "维度", render: (k) => k },
            { title: "分值", render: (_, k, i) => fmt(current?.values[i]) },
            {
              title: "权重",
              render: (_, k, i) => (
                <InputNumber
                  aria-label={k + "权重"}
                  min={0}
                  max={100}
                  value={weights[i]}
                  onChange={(n) =>
                    set(weights.map((v, j) => (i === j ? (n ?? 0) : v)))
                  }
                />
              ),
            },
            {
              title: "贡献",
              render: (_, k, i) => fmt(current?.contributions[i]),
            },
            {
              title: "依据",
              render: (_, k, i) =>
                data.research?.scores.find((x) => x.day === s.latest_day)
                  ?.scores[k] != null
                  ? "同日 V2 截面"
                  : [
                      "均线与动量",
                      "所选席位",
                      "5 期主力净额占成交比",
                      "最新有效预测分位",
                      "上涨占涨跌家数比例",
                      "盈利与成长",
                      "PE 与 PB",
                      "20 期最高收盘回落",
                    ][i],
            },
          ]}
        />
      </Card>
      <Validation history={history} bars={b} />
    </div>
  );
  const contents = [
    overview,
    <>
      <TrendPanel data={data} color={color} />
      {panel("技术分析")}
    </>,
    dragon,
    panel("资金"),
    <Quant data={data} />,
    nested("财务", "财务体检与估值", "股东情况"),
    sentiment,
    scoring,
    ai,
    nested("公告", "新闻", "原文库", "研报调研"),
  ];
  return (
    <section className="stock-study">
      <div className="stock-strip">
        <Space wrap>
          <strong
            style={{
              color: s.change_pct
                ? s.change_pct > 0
                  ? "#de5757"
                  : "#129e76"
                : undefined,
            }}
          >
            {name || symbol}　{s.latest_close ?? "—"} {fmt(s.change_pct)}%
          </strong>
          {s.latest_day ?? "暂无日线"}　成交{" "}
          {b[0]?.amount != null ? fmt(b[0].amount / 1e8) + " 亿" : "—"}　换手{" "}
          {percent(b[0]?.turnover)}　总市值{" "}
          {display(data.valuation?.[0]?.body.market_cap)}　量比{" "}
          {avg && b[0]?.volume != null ? fmt(b[0].volume / avg) : "—"}
        </Space>
        <Space>
          <Select
            aria-label="研究周期"
            value={scene}
            options={Object.keys(scenes).map((value) => ({ value }))}
            onChange={(v) => {
              change(v);
              set(scenes[v]);
            }}
          />
          {origin && (
            <Button onClick={() => visitProfile(origin)}>返回游资看板</Button>
          )}
        </Space>
      </div>
      {(seats.isError || mood.isError) && (
        <Alert
          type="warning"
          message="部分市场或席位数据读取失败，请刷新重试"
        />
      )}
      <Tabs
        destroyOnHidden
        activeKey={tab}
        onChange={go}
        items={names.map((key, i) => ({
          key,
          label: key,
          children: contents[i],
        }))}
      />
    </section>
  );
}
