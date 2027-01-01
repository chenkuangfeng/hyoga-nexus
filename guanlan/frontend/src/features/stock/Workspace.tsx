import { Sections } from "./Sections";
import { TechnicalPanel } from "../../pages/TechnicalPanel";
import { ScorePreview, ScorePanel } from "../../pages/ScorePanel";
import type { ReactNode } from "react";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  InputNumber,
  Select,
  Drawer,
  Table,
  Tabs,
  Tag,
} from "antd";
import { PriceChart, QuoteSummary } from "../../pages/TrendPanel";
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
} from "./decision";
import { Quant, Validation } from "./Validation";
import "./workspace.css";

const tabs = ["总览", "资金流向", "财务估值", "资讯公告"] as const;
type Detail =
  | "资金流向"
  | "基本面"
  | "估值"
  | "技术指标"
  | "个股游资"
  | "量化信号"
  | "市场情绪"
  | "综合评分"
  | "AI投研";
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
  panels: { key: string; label?: string; children: ReactNode }[];
}) {
  const { symbol, market } = data.item,
    b = data.daily.bars,
    s = data.daily.summary,
    origin = origins.get(symbol);
  const [tab, go] = useState("总览"),
    [selectedDay, setSelectedDay] = useState<string | null>(null),
    [detail, open] = useState<Detail>(),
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
    !!industry && detail === "市场情绪",
    industry ?? "",
  );
  const sections = (label: string, ...keys: string[]) => (
    <Sections
      label={label}
      items={keys.map((key) => ({ key, children: panel(key) }))}
    />
  );
  const panel = (key: string) => panels.find((x) => x.key === key)?.children;
  const destinations: Partial<Record<string, Detail>> = {
    资金: "资金流向",
    基本面: "基本面",
    估值: "估值",
    技术: "技术指标",
    游资: "个股游资",
    量化: "量化信号",
    情绪: "市场情绪",
    风险: "综合评分",
  };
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
  const risk =
    low != null && b[0].closing < low
      ? "收盘跌破前 20 期最低价"
      : t && b[0].closing < t.m20
        ? "收盘低于 20 期均线"
        : t
          ? "距 20 期最高收盘回落 " + percent(t.drawdown)
          : "日线样本不足";
  const positive =
    high != null && b[0].closing > high
      ? "收盘突破前 20 期最高价"
      : t && b[0].closing >= t.m20 && t.momentum > 0
        ? "收盘不低于 20 期均线，5 期动量为正"
        : t
          ? "暂未满足均线和动量条件"
          : "日线样本不足";
  const observations = (
    <>
      <div>综合评判 · {state(score)}</div>
      <div>风险预警 · {risk}</div>
      <div>利好线索 · {positive}</div>
    </>
  );
  const ai = (
    <div className="stock-stack">
      <Alert
        message="AI 投研尚未接入"
        description="以下是本地规则观察，仅使用评分与日线，没有模型推理或消息面判断。"
      />
      <Card size="small" title={"规则观察 · " + (s.latest_day ?? "暂无日线")}>
        {observations}
        {t && (
          <p>
            20 期均线 {t.m20.toFixed(2)}，5 期动量 {percent(t.momentum)}，距 20
            期最高收盘回落 {percent(t.drawdown)}。
          </p>
        )}
        {low != null && high != null && (
          <p>
            前 20 期区间 {low.toFixed(2)} — {high.toFixed(2)}
          </p>
        )}
        {score == null && (
          <p>需技术分且权重覆盖至少 70%。缺失项不按 0 分处理。</p>
        )}
      </Card>
    </div>
  );
  const tile = (title: Detail, body: ReactNode, stamp?: string | null) => (
    <button
      type="button"
      aria-label={title}
      aria-haspopup="dialog"
      className="stock-tile"
      onClick={() => {
        if (title === "技术指标") setSelectedDay(stamp ?? null);
        open(title);
      }}
    >
      <strong>
        {title}
        <small>
          {title === "AI投研" && "本地规则 · AI 未接入　"}
          {title === "技术指标" && stamp ? "日线 " + stamp : stamp}
        </small>
        <span aria-hidden>›</span>
      </strong>
      {body}
    </button>
  );
  const popularity = data.heat?.popularity;
  const overview = (
    <div className="stock-grid">
      <PriceChart
        data={data}
        events={rows.map((r) => r.day)}
        beside={(day) => (
          <aside className="stock-research" aria-label="研究摘要">
            {tile(
              "技术指标",
              <>
                <ScorePreview item={data.item} />
                <span className="stock-chip-hint">查看筹码分布与技术明细</span>
              </>,
              day,
            )}
            {tile(
              "个股游资",
              entry ? (
                <>
                  <b>游资分 {fmt(hot?.total)}</b> · {entry.label || entry.name}{" "}
                  · 净额 {amount(entry.net)} 万元
                </>
              ) : seats.isFetching ? (
                "正在读取席位"
              ) : (
                "暂无可核验席位披露"
              ),
              entry?.day,
            )}
            {tile(
              "量化信号",
              signal ? (
                <>
                  <b>量化分 {fmt(current?.values[3])}</b> ·{" "}
                  {signal.rank
                    ? "选股第 " + signal.rank + " 名"
                    : "预测分位 " + fmt(signal.percentile)}
                  {signal.size ? " / " + signal.size + " 只" : ""}{" "}
                  {signal.version ? " · 模型 v" + signal.version : ""}{" "}
                  {signal.horizon ? " · " + signal.horizon + " 期" : ""}
                </>
              ) : (
                <>量化分 {fmt(current?.values[3])} · 暂无已发布信号</>
              ),
              signal?.day,
            )}
            {tile(
              "市场情绪",
              <>
                <b>
                  人气
                  {popularity?.rank
                    ? "第 " + popularity.rank + " 名"
                    : "暂无排名"}
                </b>{" "}
                · 情绪分 {fmt(current?.values[4])}{" "}
                {industry && " · " + industry}
              </>,
              popularity?.day,
            )}
            {tile("AI投研", <>{observations}</>, s.latest_day)}
          </aside>
        )}
      />
      {!!rows.length && <small>● 橙点为龙虎榜披露日</small>}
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
            {c.name} · 收盘 {c.closing ?? "—"}
          </Tag>
        ))}
        <p>
          行业 {industry ?? "未识别"}　已观测成员{" "}
          {peers.data?.members?.length ?? "—"}
        </p>
        <Table
          size="small"
          rowKey="subject"
          dataSource={mood.data?.boards ?? []}
          columns={[
            { title: "行业", dataIndex: "subject" },
            {
              title: "成交额",
              dataIndex: "amount",
              defaultSortOrder: "descend",
              sorter: (a, b) => a.amount - b.amount,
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
  const technical = (
    <TechnicalPanel
      symbol={symbol}
      latest={selectedDay ?? s.latest_day}
      currency={s.currency}
    />
  );
  const details: Record<Detail, ReactNode> = {
    技术指标: (
      <div className="stock-stack">
        <ScorePanel item={data.item} color={color} />
        {technical}
      </div>
    ),
    资金流向: panel("资金"),
    基本面: panel("财务"),
    估值: panel("财务体检与估值"),
    个股游资: dragon,
    量化信号: <Quant data={data} />,
    市场情绪: sentiment,
    综合评分: scoring,
    AI投研: ai,
  };
  const bodies = {
    总览: overview,
    资金流向: panel("资金"),
    财务估值: sections(
      "财务估值分类",
      "财务",
      "财务体检与估值",
      "历史基本面",
      "股东情况",
      "财务明细",
    ),
    资讯公告: sections("资讯公告分类", "公告", "新闻", "研报调研", "原文库"),
  };
  return (
    <section className="stock-study">
      <QuoteSummary data={data}>
        <div className="stock-hero">
          <div className="gl-line">
            <button
              className="stock-total"
              aria-label="综合评分"
              aria-haspopup="dialog"
              onClick={() => open("综合评分")}
            >
              规则综合分 · V3　评分明细 ›
            </button>
            <Select
              aria-label="研究周期"
              value={scene}
              options={Object.keys(scenes).map((value) => ({ value }))}
              onChange={(v) => {
                change(v);
                set(scenes[v]);
              }}
            />
          </div>
          <div className="gl-line">
            <b>{fmt(score)}</b>
            <span>
              {state(score)}
              <br />
              覆盖 {fmt(current?.coverage)}%
            </span>
            <span>
              日线 {s.latest_day ?? "—"}
              <br />
              较上期 {score != null && prev != null ? fmt(score - prev) : "—"}
            </span>
          </div>
          <div className="stock-bars">
            {dimensions.map((k, i) => (
              <button
                key={k}
                aria-haspopup="dialog"
                onClick={() => {
                  if (k === "技术") setSelectedDay(null);
                  open(destinations[k] ?? "综合评分");
                }}
              >
                {k === "风险" ? "风险防御" : k}{" "}
                <i>
                  <span style={{ width: (current?.values[i] ?? 0) + "%" }} />
                </i>
                <strong>{fmt(current?.values[i])}</strong>
              </button>
            ))}
          </div>
        </div>
      </QuoteSummary>
      {(seats.isError || mood.isError) && (
        <Alert
          type="warning"
          message="部分市场或席位数据读取失败，请刷新重试"
        />
      )}
      <Tabs
        size="small"
        className="gl-list-tabs"
        destroyOnHidden
        activeKey={tab}
        onChange={go}
        items={tabs.map((key) => ({ key, label: key, children: bodies[key] }))}
      />
      <Drawer
        title={detail}
        width="min(1080px, 100vw)"
        open={!!detail}
        destroyOnHidden
        onClose={() => open(undefined)}
      >
        <div className="stock-study gl-page-body">
          {detail && details[detail]}
        </div>
      </Drawer>
    </section>
  );
}
