import { useState } from "react";
import {
  App,
  Button,
  Drawer,
  Empty,
  Input,
  InputNumber,
  Progress,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
} from "antd";
import { useMutation, useQuery } from "@tanstack/react-query";
import { request, queryClient } from "../api";
import type { StockOverview } from "../types";
import "./score.css";

const modules = ["ma", "macd", "vol", "rsi", "kdj", "boll"] as const;
type Module = (typeof modules)[number];
type Metric =
  | `${Module}Score`
  | "totalScore"
  | "baseScore"
  | "riskScore"
  | "scoreChange1d"
  | "scoreChange3d"
  | "scoreChange5d"
  | "scoreChange10d"
  | "scoreAvg5d"
  | "scoreAvg10d"
  | "scoreMax20d"
  | "scoreMin20d"
  | "percentile"
  | "rank";
type Score = Record<Metric, number | null> & {
  stockCode: string;
  stockName: string;
  tradeDate: string;
  ruleVersion: string;
  status: string;
  grade: string | null;
  gradeName: string | null;
  trendLabel: string | null;
  validDays?: number;
  requiredDays?: number;
  scoreDetails: {
    indicator: string;
    condition: string;
    matched: boolean;
    values: Record<string, number | string | null>;
    score: number;
    maxScore: number;
  }[];
  riskDetails: {
    reason: string;
    values: Record<string, number | string | null>;
    points: number;
    deduction: number;
    note: string;
  }[];
};
type Results = {
  items: Score[];
  ruleVersion: string;
  tradeDate?: string;
  errors?: string[];
};
type Version = {
  version: string;
  active: boolean;
  config: Record<string, unknown>;
};
const fields: Record<Metric, string> = {
  totalScore: "综合分",
  baseScore: "基础分",
  riskScore: "风险扣分",
  maScore: "MA",
  macdScore: "MACD",
  volScore: "VOL",
  rsiScore: "RSI",
  kdjScore: "KDJ",
  bollScore: "BOLL",
  scoreChange1d: "1日变化",
  scoreChange3d: "3日变化",
  scoreChange5d: "5日变化",
  scoreChange10d: "10日变化",
  scoreAvg5d: "5日均分",
  scoreAvg10d: "10日均分",
  scoreMax20d: "20日最高",
  scoreMin20d: "20日最低",
  rank: "排名",
  percentile: "百分位",
};
const fmt = (v: number | null | undefined) => (v == null ? "—" : v.toFixed(2));
const reasons: Record<string, string> = {
  pending: "待计算",
  missing: "行情缺失或口径不符",
  insufficient: "数据不足",
  suspended: "停牌或无成交",
};
function status(s?: Score) {
  return s?.grade
    ? s.grade + " · " + s.gradeName
    : s?.status === "insufficient"
      ? `数据不足（${s.validDays}/${s.requiredDays}）`
      : (reasons[s?.status ?? "pending"] ?? "待计算");
}
function values(data: Record<string, number | string | null>) {
  return Object.entries(data)
    .map(([k, v]) => k + " " + (typeof v === "number" ? fmt(v) : (v ?? "—")))
    .join("　");
}

/** 历史折线以交易记录定位，缺分断线，点击查看当天同版本的所有明细。 */
function History({
  items,
  select,
}: {
  items: Score[];
  select: (s: Score) => void;
}) {
  const rows = items.slice().reverse();
  const x = (i: number) => 12 + (676 * i) / Math.max(1, rows.length - 1);
  return (
    <>
      <svg
        className="gl-score-history"
        viewBox="0 0 700 148"
        role="img"
        aria-label="历史技术评分，纵轴 0 至 100"
      >
        {[0, 50, 100].map((v) => (
          <path
            key={v}
            d={`M0 ${130 - v * 1.15}H700`}
            stroke="var(--gl-border)"
          />
        ))}
        <path
          d={rows
            .map((s, i) =>
              s.totalScore == null
                ? ""
                : `${rows[i - 1]?.totalScore == null ? "M" : "L"}${x(i)} ${130 - s.totalScore * 1.15}`,
            )
            .join(" ")}
          stroke="currentColor"
          strokeWidth={2}
          fill="none"
        />
        {rows.map((s, i) =>
          s.totalScore == null ? null : (
            <circle
              key={s.tradeDate}
              cx={x(i)}
              cy={130 - s.totalScore * 1.15}
              r={3}
              fill="currentColor"
              onClick={() => select(s)}
            >
              <title>
                {s.tradeDate} · {fmt(s.totalScore)}
              </title>
            </circle>
          ),
        )}
      </svg>
      <Table
        size="small"
        rowKey="tradeDate"
        dataSource={items}
        pagination={{ pageSize: 10, showSizeChanger: false }}
        scroll={{ x: "max-content" }}
        columns={[
          {
            title: "交易日期",
            render: (_, s) => (
              <Button type="link" onClick={() => select(s)}>
                {s.tradeDate}
              </Button>
            ),
          },
          { title: "评级", render: (_, s) => status(s) },
          ...(
            [
              "totalScore",
              "scoreChange1d",
              "scoreChange3d",
              "scoreChange5d",
              "scoreChange10d",
              "scoreAvg5d",
              "scoreAvg10d",
              "scoreMax20d",
              "scoreMin20d",
            ] as const
          ).map((k) => ({
            title: fields[k],
            render: (_: unknown, s: Score) => fmt(s[k]),
          })),
        ]}
      />
    </>
  );
}

function Details({ score: s }: { score: Score }) {
  return (
    <>
      <p>
        {s.tradeDate}　{status(s)}　基础 {fmt(s.baseScore)}　扣分{" "}
        {fmt(s.riskScore)}　综合
        <b>{fmt(s.totalScore)}</b>　{s.trendLabel}
        {s.percentile != null && (
          <span>　自选池百分位 {fmt(s.percentile)}%</span>
        )}
      </p>
      <h4>风险扣分</h4>
      {s.riskDetails.length ? (
        s.riskDetails.map((r, i) => (
          <div key={i} className="gl-rule-row">
            <span>
              {r.reason}
              <br />
              <small>{values(r.values)}</small>
            </span>
            <b>
              扣 {fmt(r.deduction)} / {fmt(r.points)} {r.note}
            </b>
          </div>
        ))
      ) : (
        <p>{s.totalScore == null ? "尚未评分" : "未触发风险规则"}</p>
      )}
      <h4>分项明细</h4>
      {s.scoreDetails.map((r, i) => (
        <div key={i} className="gl-rule-row">
          <span>
            <Tag color={r.matched ? "cyan" : undefined}>
              {r.indicator.toUpperCase()} · {r.matched ? "命中" : "未命中"}
            </Tag>
            {r.condition}
            <br />
            <small>{values(r.values)}</small>
          </span>
          <b>
            {fmt(r.score)} / {fmt(r.maxScore)}
          </b>
        </div>
      ))}
    </>
  );
}

function Ranking({ version, day }: { version: string; day: string }) {
  const [field, setField] = useState<Metric>("totalScore");
  const [min, setMin] = useState<number | null>(null),
    [max, setMax] = useState<number | null>(null);
  const [direction, setDirection] = useState("desc");
  const query = useQuery({
    queryKey: ["scores", "pool", version, day, field, min, max, direction],
    queryFn: () =>
      request<Results>("scores/query", "POST", {
        tradeDate: day || undefined,
        ruleVersion: version || undefined,
        details: false,
        sortBy: field,
        direction,
        minimum: min == null ? {} : { [field]: min },
        maximum: max == null ? {} : { [field]: max },
        limit: 10000,
      }),
  });
  const keys = Array.from(
    new Set<Metric>([
      "totalScore",
      field,
      "scoreChange5d",
      "riskScore",
      ...modules.map((m) => `${m}Score` as Metric),
    ]),
  );
  return (
    <>
      <Space wrap>
        <Select
          aria-label="排名字段"
          value={field}
          options={Object.entries(fields).map(([value, label]) => ({
            value,
            label,
          }))}
          onChange={(v) => {
            setField(v);
            setMin(null);
            setMax(null);
          }}
        />
        <Select
          value={direction}
          options={[
            { value: "desc", label: "降序" },
            { value: "asc", label: "升序" },
          ]}
          onChange={setDirection}
        />
        <InputNumber placeholder="最低" value={min} onChange={setMin} />
        <InputNumber placeholder="最高" value={max} onChange={setMax} />
      </Space>
      <p>
        {query.error?.message ?? query.data?.tradeDate}
        　同日同版本自选池，筛选不改变排名。百分位表示得分不高于该股的占比。
      </p>
      <Table<Score>
        size="small"
        rowKey="stockCode"
        loading={query.isFetching}
        dataSource={query.data?.items ?? []}
        scroll={{ x: "max-content" }}
        columns={[
          { title: "排名", render: (_, s) => s.rank ?? "—" },
          { title: "股票", render: (_, s) => s.stockName + " " + s.stockCode },
          { title: "评级", render: (_, s) => status(s) },
          ...keys.map((k) => ({
            title: fields[k],
            render: (_: unknown, s: Score) => fmt(s[k]),
          })),
        ]}
      />
    </>
  );
}

/** 与技术评分抽屉复用当前版本的最新持久化成绩，历史日线选点不改写评分日期。 */
export function ScorePreview({ item }: { item: StockOverview["item"] }) {
  const history = useQuery({
    queryKey: ["scores", "history", item.symbol, "", "", false],
    queryFn: () =>
      request<Results>("scores/history/" + item.symbol + "?limit=1"),
    enabled: item.in_watchlist,
    staleTime: 30000,
  });
  const score = history.data?.items?.[0];
  if (!item.in_watchlist) return <>加入自选后参与技术评分</>;
  if (history.isError) return <>评分读取失败</>;
  if (history.isLoading) return <>读取评分中…</>;
  return (
    <>
      <b>综合评分 {fmt(score?.totalScore)}</b> · {status(score)}{" "}
      {score?.rank && " · 第 " + score.rank + " 名"}
      <br />
      {score?.tradeDate} {score?.trendLabel}{" "}
      {score?.scoreChange1d != null &&
        " · 日变化 " +
          (score.scoreChange1d > 0 ? "+" : "") +
          fmt(score.scoreChange1d)}
    </>
  );
}

/** 评分来自服务端持久化结果。查看历史版本不会自动改变调度所用版本。 */
export function ScorePanel({
  item,
  color,
}: {
  item: StockOverview["item"];
  color: string;
}) {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false),
    [day, setDay] = useState(""),
    [version, setVersion] = useState(""),
    [tab, setTab] = useState("details");
  const [chosen, setChosen] = useState<Score>();
  const versions = useQuery({
    queryKey: ["scores", "versions"],
    queryFn: () => request<Version[]>("scores/rules"),
    enabled: open,
  });
  const history = useQuery({
    queryKey: ["scores", "history", item.symbol, version, day, open],
    queryFn: () =>
      request<Results>(
        `scores/history/${item.symbol}?${new URLSearchParams({ limit: open ? "90" : "1", ...(version ? { ruleVersion: version } : {}), ...(day ? { tradeDate: day } : {}) })}`,
      ),
    enabled: item.in_watchlist,
    refetchInterval: 60000,
  });
  const run = useMutation({
    mutationFn: (all: boolean) =>
      request<Results>("scores/run", "POST", {
        symbols: all ? undefined : [item.symbol],
        ruleVersion: version || undefined,
        tradeDate: day || undefined,
        rebuild: true,
        details: false,
      }),
    onSuccess: async (data) => {
      setChosen(undefined);
      if (data?.errors?.length)
        message.warning("计算失败 " + data.errors.join("、"));
      else message.success("评分计算完成");
      await queryClient.invalidateQueries({ queryKey: ["scores"] });
    },
    onError: (e) => message.error(e.message),
  });
  const latest = history.data?.items?.[0];
  const s = day && latest?.tradeDate !== day ? undefined : latest;
  const selected = chosen ?? s;
  const change = (key: "scoreChange1d" | "scoreChange5d") =>
    s?.[key] == null ? "—" : fmt(s[key]);
  return (
    <div className="gl-technical-score">
      <div className="gl-line">
        <strong>技术指标综合评分</strong>
        <Button type="link" size="small" onClick={() => setOpen(true)}>
          明细与排名
        </Button>
      </div>
      {!item.in_watchlist ? (
        <small>加入自选后参与评分</small>
      ) : history.isLoading ? (
        <Spin />
      ) : history.error ? (
        <Button onClick={() => history.refetch()}>重新读取评分</Button>
      ) : (
        <>
          <div className="gl-score">
            <Progress
              type="circle"
              size={60}
              percent={s?.totalScore ?? 0}
              strokeColor={color}
              format={() => (
                <b style={{ fontSize: 15 }}>{fmt(s?.totalScore)}</b>
              )}
            />
            <div>
              <div className="gl-line">
                <strong>{status(s)}</strong>
                <span>{s?.rank ? `第 ${s.rank} 名` : "未排名"}</span>
              </div>
              <small>
                {s?.tradeDate ?? day}　{history.data?.ruleVersion}　风险扣分{" "}
                {fmt(s?.riskScore)}
              </small>
              {!s && (
                <Button
                  size="small"
                  loading={run.isPending}
                  onClick={() => run.mutate(false)}
                >
                  计算本股
                </Button>
              )}
            </div>
          </div>
          <div className="gl-score-parts">
            {modules.map((m) => (
              <span key={m}>
                {m.toUpperCase()} <b>{fmt(s?.[`${m}Score`])}</b>
              </span>
            ))}
          </div>
          <small>
            1日 {change("scoreChange1d")}　5日 {change("scoreChange5d")}　
            {s?.trendLabel}
          </small>
        </>
      )}
      <Drawer
        title={item.name + " · 技术指标综合评分"}
        width="min(880px,100vw)"
        open={open}
        onClose={() => setOpen(false)}
      >
        <Space wrap>
          <Select
            aria-label="评分版本"
            style={{ minWidth: 120 }}
            value={version}
            options={[
              { value: "", label: "当前版本" },
              ...(versions.data ?? []).map((v) => ({
                value: v.version,
                label: v.version,
              })),
            ]}
            onChange={(v) => {
              setVersion(v);
              setChosen(undefined);
            }}
          />
          <input
            aria-label="评分交易日期"
            type="date"
            value={day}
            onChange={(e) => {
              setDay(e.target.value);
              setChosen(undefined);
            }}
          />
          <Button
            disabled={!item.in_watchlist || run.isPending}
            onClick={() => run.mutate(false)}
          >
            重算本股
          </Button>
          <Button
            type="primary"
            loading={run.isPending}
            onClick={() => run.mutate(true)}
          >
            重算自选池
          </Button>
        </Space>
        <p>
          仅使用不复权日线，上海时间 18
          点后纳入当日数据。重算至所选日期，留空取最新收盘。评分不代表未来收益。
        </p>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "details",
              label: "评分明细",
              children: selected ? (
                <Details score={selected} />
              ) : (
                <Empty description={history.error?.message ?? "暂无当日评分"} />
              ),
            },
            {
              key: "history",
              label: "历史趋势",
              children: (
                <History
                  items={history.data?.items ?? []}
                  select={(row) => {
                    setChosen(row);
                    setTab("details");
                  }}
                />
              ),
            },
            {
              key: "pool",
              label: "自选排名",
              children: <Ranking version={version} day={day} />,
            },
            {
              key: "config",
              label: "评分规则",
              children: (
                <RuleEditor
                  key={version || versions.data?.[0]?.version}
                  current={
                    versions.data?.find((v) => v.version === version) ||
                    versions.data?.[0]
                  }
                  onSave={(v) => {
                    setVersion(v);
                    setChosen(undefined);
                  }}
                />
              ),
            },
          ]}
        />
      </Drawer>
    </div>
  );
}

function RuleEditor({
  current,
  onSave,
}: {
  current?: Version;
  onSave: (v: string) => void;
}) {
  const { message } = App.useApp();
  const [name, setName] = useState(""),
    [config, setConfig] = useState<string>();
  const save = useMutation({
    mutationFn: async (activate: boolean) => {
      if (activate && current)
        return request("scores/rules/" + current.version + "/activate", "POST");
      return request("scores/rules", "POST", {
        version: name,
        config: JSON.parse(config ?? JSON.stringify(current?.config)),
      });
    },
    onSuccess: async (_, activate) => {
      await queryClient.invalidateQueries({ queryKey: ["scores"] });
      onSave(activate ? current!.version : name);
      message.success("评分版本已保存");
    },
    onError: (e) => message.error(e.message),
  });
  if (!current) return <Empty description="暂无版本" />;
  return (
    <>
      <Space wrap>
        <b>{current.version}</b>
        <Button
          disabled={current.active || save.isPending}
          onClick={() => save.mutate(true)}
        >
          {current.active ? "已启用" : "启用该版本"}
        </Button>
        <Input
          placeholder="新版本号"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Button
          disabled={!name || save.isPending}
          onClick={() => save.mutate(false)}
        >
          另存版本
        </Button>
      </Space>
      <p>
        权重总和须为 100，权重 0
        表示停用。分档阈值递增，分值从低档到高档填写。新版本须单独启用才参与自动评分。
      </p>
      <Input.TextArea
        aria-label="评分参数"
        rows={18}
        value={config ?? JSON.stringify(current.config, null, 2)}
        onChange={(e) => setConfig(e.target.value)}
      />
    </>
  );
}
