import { useState } from "react";
import { Empty, Progress, Segmented } from "antd";
import { ProCard } from "@ant-design/pro-components";
import type { StockOverview, CollectedFact } from "../types";
import { formatPrice, formatRatioPct } from "../Market";
import {
  aggregate,
  analyze,
  average,
  display,
  intraday,
  numeric,
} from "./trend";
import "./trend.css";

const tone = (n: number | null) =>
  n == null || Math.abs(n) < 1e-8
    ? "var(--gl-muted)"
    : n > 0
      ? "var(--rise)"
      : "var(--fall)";
const colors = ["#d68612", "#9770dc", "#079a91", "#bc598c"];
const periods = [5, 10, 20, 60];

/** 量价图按相同的交易序号定位，均线预热保留可视窗口之前的历史。 */
function PriceChart({ data }: { data: StockOverview }) {
  const [period, setPeriod] = useState("日K");
  const [cursor, select] = useState<number>();
  const minute = period === "分时";
  const rows = minute
    ? intraday(data.minutes ?? [])
    : aggregate(data.daily.bars, period);
  const points = rows.slice(minute ? 0 : -90);
  const count = points.length;
  const index = Math.min(cursor ?? count - 1, count - 1);
  const active = points[index];
  const price = (n: number | null) =>
    formatPrice(n, data.daily.summary.currency);
  const lines = minute
    ? [{ name: "分时", color: "#2982db", values: points.map((b) => b.closing) }]
    : periods.map((n, j) => ({
        name: "MA" + n,
        color: colors[j],
        values: points.map((_, i) => average(rows, rows.length - count + i, n)),
      }));
  const values = [
    ...points.flatMap((b) => [b.high, b.low]),
    ...lines.flatMap((l) => l.values.filter((v): v is number => v != null)),
  ];
  const high = Math.max(...values),
    low = Math.min(...values);
  const volume = Math.max(1, ...points.map((b) => b.volume ?? 0));
  const y = (n: number) =>
    high === low ? 110 : 12 + (196 * (high - n)) / (high - low);
  const dx = 620 / count,
    x = (i: number) => 64 + dx * (i + 0.5);
  const w = Math.min(18, dx * 0.67);
  return (
    <>
      <div className="gl-line">
        <strong>行情走势</strong>
        <Segmented
          options={["分时", "日K", "周K", "月K"]}
          value={period}
          onChange={(v) => {
            setPeriod(v);
            select(undefined);
          }}
        />
      </div>
      {!active ? (
        <Empty
          description={
            minute ? "暂无本地分时记录，请同步分钟数据" : "暂无本地日线"
          }
        />
      ) : values.some((v) => !Number.isFinite(v) || v <= 0) ? (
        <Empty description="价格数据不完整" />
      ) : (
        <>
          <div className="gl-legend">
            {minute && data.minutes?.[0]?.business_date} {active.day}　
            {minute
              ? "价格 " + price(active.closing)
              : "开 " +
                price(active.opening) +
                "　高 " +
                price(active.high) +
                "　低 " +
                price(active.low) +
                "　收 " +
                price(active.closing)}
            　量 {display(active.volume)}
            {minute && data.item.market === "HK" ? "（原值）" : " 股"}
          </div>
          <div className="gl-legend">
            {lines.map((l) => (
              <b key={l.name} style={{ color: l.color }}>
                {l.name} {price(l.values[index])}
              </b>
            ))}
          </div>
          <svg
            className="gl-quotes"
            viewBox="0 0 700 322"
            preserveAspectRatio="none"
            role="img"
            aria-label={period + "价格与成交量，左右键查看各期"}
            tabIndex={0}
            onKeyDown={(e) => {
              if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
                e.preventDefault();
                select(
                  Math.max(
                    0,
                    Math.min(
                      count - 1,
                      index + (e.key === "ArrowLeft" ? -1 : 1),
                    ),
                  ),
                );
              }
            }}
            onPointerMove={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              select(
                Math.max(
                  0,
                  Math.min(
                    count - 1,
                    Math.floor(
                      (((e.clientX - r.left) * 700) / r.width - 64) / dx,
                    ),
                  ),
                ),
              );
            }}
            onPointerLeave={() => select(undefined)}
          >
            {[0, 1, 2, 3, 4].map((i) => (
              <g key={i}>
                <path d={`M64 ${12 + i * 49}H684`} stroke="var(--gl-border)" />
                <text x="60" y={16 + i * 49} textAnchor="end">
                  {price(high - ((high - low) * i) / 4)}
                </text>
              </g>
            ))}
            <text y="239">成交量</text>
            <text y="258">
              {points.some((b) => b.volume != null) ? display(volume) : "暂无"}
            </text>
            {points.map((b, i) => {
              const color = tone(
                b.closing - (minute && i ? points[i - 1].closing : b.opening),
              );
              const v = ((b.volume ?? 0) * 64) / volume;
              return (
                <g key={i} fill={color}>
                  {!minute && (
                    <>
                      <path
                        stroke={color}
                        d={`M${x(i)} ${y(b.high)}V${y(b.low)}`}
                      />
                      <rect
                        x={x(i) - w / 2}
                        width={w}
                        y={y(Math.max(b.opening, b.closing))}
                        height={Math.max(
                          1.4,
                          Math.abs(y(b.opening) - y(b.closing)),
                        )}
                      />
                    </>
                  )}
                  <rect
                    x={x(i) - w / 2}
                    width={w}
                    y={294 - v}
                    height={v}
                    opacity=".78"
                  />
                  {(i === 0 ||
                    i === count - 1 ||
                    (i % Math.ceil(count / 5) === 0 &&
                      count - 1 - i >= count / 9)) && (
                    <text
                      x={x(i)}
                      textAnchor={i === count - 1 ? "end" : "middle"}
                      y="315"
                    >
                      {minute ? b.day : b.day.slice(2)}
                    </text>
                  )}
                </g>
              );
            })}
            {lines.map((l) => (
              <polyline
                key={l.name}
                points={l.values
                  .map((v, i) => (v == null ? "" : x(i) + "," + y(v)))
                  .join(" ")}
                fill="none"
                stroke={l.color}
                strokeWidth="1.8"
              />
            ))}
            <path
              d={`M${x(index)} 5V295`}
              stroke="currentColor"
              opacity=".4"
              strokeDasharray="4 4"
            />
            <circle
              cx={x(index)}
              cy={y(active.closing)}
              r="3"
              fill="currentColor"
            />
          </svg>
          <small>
            {minute
              ? "按本地采样点展示"
              : "最近 " +
                count +
                " 期 · 不复权 · 均线按所选周期计算" +
                (period === "日K" ? "" : " · 首尾周期可能不完整")}
          </small>
        </>
      )}
    </>
  );
}

/** 价格、估值和技术信号各自标注数据时点。 */
export function TrendPanel({
  data,
  color,
}: {
  data: StockOverview;
  color: string;
}) {
  const {
    daily: { bars, summary: s },
    valuation,
    events,
  } = data;
  const b = bars[0],
    v = valuation[0]?.body,
    info = events["证券"]?.[0]?.body;
  const price = (n?: number | null) => formatPrice(n, s.currency);
  // 和自选列表采用同一快照优先级，跨日时不混用上一交易日的量价。
  const snapshot = data.snapshot;
  const snap =
    snapshot &&
    snapshot.business_date >= (s.latest_day ?? "") &&
    numeric(snapshot.body.last) != null
      ? snapshot.body
      : null;
  const quote = snap
    ? {
        closing: numeric(snap.last),
        opening: numeric(snap.open),
        high: numeric(snap.high),
        low: numeric(snap.low),
        change: numeric(snap.change),
        change_pct: numeric(snap.change_pct),
        turnover: numeric(snap.turnover),
        amplitude: numeric(snap.amplitude),
        volume: numeric(snap.volume ?? snap.cum_volume),
        amount: numeric(snap.amount ?? snap.cum_amount),
      }
    : b;
  const prev = snap
    ? numeric(snap.prev_close)
    : (b?.previous_close ?? s.prev_close);
  const diff =
    quote?.change ??
    (quote?.closing != null && prev ? quote.closing - prev : null);
  const pct = quote?.change_pct ?? (diff != null && prev ? diff / prev : null);
  const { score, trend, volume, rsi, history } = analyze(bars);
  const metrics = [
    ["今开", price(quote?.opening)],
    ["昨收", price(prev)],
    ["最高", price(quote?.high)],
    ["最低", price(quote?.low)],
    ["换手率", formatRatioPct(quote?.turnover)],
    ["振幅", formatRatioPct(quote?.amplitude)],
    ["成交量（股）", display(quote?.volume)],
    ["成交额", display(quote?.amount)],
    ["市盈率", display(v?.pe ?? snap?.pe_ttm)],
    ["市净率", display(v?.pb ?? snap?.pb)],
    ["总市值", display(v?.market_cap)],
    ["流通市值", display(v?.float_cap)],
  ];
  return (
    <div className="gl-stock-focus gl-tabular">
      <ProCard bordered>
        <div className="gl-line">
          <div className="gl-price" style={{ color: tone(diff) }}>
            <strong>{price(quote?.closing)}</strong>{" "}
            {diff != null && diff > 0 ? "+" : ""}
            {price(diff)}　{formatRatioPct(pct, true)}
          </div>
          <small>
            数据日期{" "}
            {snap ? snapshot?.business_date + " · 快照" : (s.latest_day ?? "—")}{" "}
            · {s.currency}
          </small>
        </div>
        <div className="gl-metrics">
          {metrics.map(([label, value]) => (
            <div key={label}>
              {label}
              <strong>{value}</strong>
            </div>
          ))}
        </div>
        <small>
          {String(info?.board ?? data.item.market)}　上市{" "}
          {String(info?.list_date ?? "—")}　估值日期{" "}
          {valuation[0]?.business_date ??
            (snap ? snapshot?.business_date : "—")}
          　近90期高低 {price(s.high_90)} / {price(s.low_90)}
        </small>
      </ProCard>
      <ProCard bordered>
        <div className="gl-line">
          <strong>综合评分</strong>
          <small>日线技术面 · 满分 100</small>
        </div>
        <div className="gl-score">
          <Progress
            type="circle"
            size={70}
            percent={score ?? 0}
            strokeColor={color}
            format={() => <b>{score ?? "—"}</b>}
          />
          <div>
            {(
              [
                ["价格趋势", 40, trend?.score],
                ["RSI 动量", 30, rsi],
                ["量能方向", 30, volume],
              ] as const
            ).map(([name, weight, n]) => (
              <div className="gl-line" key={name}>
                <small>
                  {name} · {weight}%
                </small>
                <b>{n == null ? "—" : Math.round(n)}</b>
              </div>
            ))}
          </div>
        </div>
        {trend ? (
          <small>
            {bars[20].day} 至 {b.day}
            <br />
            区间涨跌 {formatRatioPct(trend.change, true)}　最大回撤{" "}
            {formatRatioPct(trend.drawdown)}
          </small>
        ) : (
          <small>暂不评分，需连续 21 条有效日线，当前 {bars.length} 条。</small>
        )}
        {trend && volume == null && (
          <small>成交量缺失或合计为零，暂不评分。</small>
        )}
        <details>
          <summary>评分怎么算？</summary>按上方权重加总取整。趋势分为 50 加 50
          乘近 20 期净价差与绝对价差总和之比，全平记 50。动量使用日线
          RSI14，量能为近 20
          期上涨日成交量占比，平盘量计半。回撤按收盘价从此前峰值的最大跌幅计算。除权除息会影响结果，分数不代表未来涨幅。
        </details>
      </ProCard>
      <ProCard bordered>
        <PriceChart data={data} />
      </ProCard>
      <ProCard bordered>
        <IndicatorCharts history={history} currency={s.currency} />
      </ProCard>
    </div>
  );
}

/** 专题柱图以零为基线，按业务日期从早到晚排列。 */
export function FactChart({
  rows,
  field,
  title,
  ratio,
  period,
}: {
  rows: CollectedFact[];
  field: string;
  title: string;
  ratio?: boolean;
  period?: string;
}) {
  const items = rows
    .slice()
    .reverse()
    .flatMap((r) => {
      const value = numeric(r.body[field]);
      return value == null
        ? []
        : [
            {
              value,
              date: String(r.body.report_period ?? r.business_date),
              id: r.id,
            },
          ];
    });
  if (!items.length) return null;
  const max = Math.max(0, ...items.map((i) => i.value)),
    min = Math.min(0, ...items.map((i) => i.value)),
    scale = 110 / (max - min || 1);
  return (
    <div className="gl-fact">
      <strong>{title}</strong>
      <div>
        {items.map(({ value, date, id }) => (
          <div key={id}>
            <b title={String(value)}>
              {ratio ? formatRatioPct(value) : display(value)}
            </b>
            <div style={{ position: "relative", height: 110 }}>
              <div
                style={{
                  position: "absolute",
                  top: max * scale,
                  width: "100%",
                  borderTop: "1px solid var(--gl-border)",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "30%",
                  width: "40%",
                  background: value < 0 ? "var(--fall)" : "var(--rise)",
                  top: (max - Math.max(value, 0)) * scale,
                  height: Math.abs(value) * scale,
                }}
              />
            </div>
            <small title={date}>
              {period === "年度"
                ? date.slice(0, 4)
                : period
                  ? date.slice(2, 7).replace("-", "/")
                  : date}
            </small>
          </div>
        ))}
      </div>
    </div>
  );
}

type IndicatorHistory = ReturnType<typeof analyze>["history"];

/** 三图共用日线索引。空值切断路径，避免跨越缺失记录连线。 */
function IndicatorCharts({
  history,
  currency,
}: {
  history: IndicatorHistory;
  currency: string;
}) {
  const [cursor, setCursor] = useState<number>();
  const end = history.length - 1;
  const index = Math.min(cursor ?? end, end);
  const point = history[index];
  if (!point)
    return (
      <>
        <strong>技术指标</strong>
        <Empty description="暂无日线数据" />
      </>
    );
  const x = (i: number) => (end ? 4 + (312 * i) / end : 316);
  const signal = (n: number | null) => (
    <b style={{ color: tone(n) }}>
      {n == null ? "—" : Math.abs(n) < 1e-8 ? "中性" : n > 0 ? "看涨" : "看跌"}
    </b>
  );
  function chart(
    name: string,
    series: (number | null)[][],
    need: number,
    levels: number[] = [],
  ) {
    const values = series.flat().filter((v): v is number => v != null);
    if (!values.length)
      return <div className="gl-indicator-empty">需至少 {need} 条有效日线</div>;
    const high = Math.max(...values, ...levels),
      low = Math.min(...values, ...levels);
    const y = (v: number) =>
      high === low ? 32 : 5 + (54 * (high - v)) / (high - low);
    return (
      <svg
        role="img"
        aria-label={name + "日线走势"}
        viewBox="0 0 320 64"
        preserveAspectRatio="none"
        onPointerMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setCursor(
            Math.max(
              0,
              Math.min(
                end,
                Math.round(
                  ((((e.clientX - r.left) * 320) / r.width - 4) * end) / 312,
                ),
              ),
            ),
          );
        }}
      >
        {levels
          .filter((v) => v !== 0 && v !== 100)
          .map((v) => (
            <path
              key={v}
              stroke="currentColor"
              opacity=".22"
              strokeDasharray="3 3"
              d={`M0 ${y(v)}H320`}
            />
          ))}
        <path
          stroke="currentColor"
          opacity=".35"
          strokeDasharray="3 3"
          d={`M${x(index)} 0V64`}
        />
        {series.map((line, j) => {
          const color =
            series.length === 1 ? "#188f99" : (colors[j] ?? "currentColor");
          const selected = line[index];
          return (
            <g key={j} fill={color}>
              <path
                stroke={color}
                fill="none"
                strokeWidth={1.7}
                strokeLinecap="round"
                vectorEffect="non-scaling-stroke"
                d={line
                  .map((v, i) =>
                    v == null
                      ? ""
                      : `${line[i - 1] == null ? "M" : "L"}${x(i)} ${y(v)}`,
                  )
                  .join(" ")}
              />
              {selected != null && (
                <circle cx={x(index)} cy={y(selected)} r="2.8" />
              )}
            </g>
          );
        })}
      </svg>
    );
  }
  const { kdj, rsi, ma } = point;
  return (
    <div
      className="gl-indicators"
      tabIndex={0}
      role="group"
      aria-label="技术指标，左右键切换交易日"
      onPointerLeave={() => setCursor(undefined)}
      onBlur={() => setCursor(undefined)}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          setCursor(
            Math.max(
              0,
              Math.min(end, index + (e.key === "ArrowLeft" ? -1 : 1)),
            ),
          );
        }
      }}
    >
      <div className="gl-line">
        <strong>技术指标</strong>
        <small>日线 · {point.day}</small>
      </div>
      <div className="gl-line" title="K 高于 D 看涨，低于 D 看跌">
        <strong>KDJ</strong>
        {(["k", "d", "j"] as const).map((key, j) => (
          <span key={key} style={{ color: colors[j] }}>
            {key.toUpperCase()} {display(kdj?.[key])}
          </span>
        ))}
        {signal(kdj ? kdj.k - kdj.d : null)}
      </div>
      {chart(
        "KDJ",
        (["k", "d", "j"] as const).map((key) =>
          history.map((p) => p.kdj?.[key] ?? null),
        ),
        9,
        [20, 80],
      )}
      <div className="gl-line">
        <strong>RSI14　{display(rsi)}</strong>
        <small>参考线 30 / 50 / 70</small>
        {signal(rsi == null ? null : rsi - 50)}
      </div>
      {chart("RSI14", [history.map((p) => p.rsi)], 15, [0, 30, 50, 70, 100])}
      <div className="gl-line">
        <strong>均线 MA</strong>
        <span>收盘 {formatPrice(point.close, currency)}</span>
      </div>
      <div className="gl-ma-grid">
        {ma.map(({ n, value }, j) => (
          <span key={n} title="收盘高于均线看涨，低于均线看跌">
            <b style={{ color: colors[j] }}>MA{n}</b>{" "}
            {formatPrice(value, currency)}{" "}
            {signal(value == null ? null : point.close - value)}
          </span>
        ))}
      </div>
      {chart(
        "均线",
        [
          ...ma.map((_, j) => history.map((p) => p.ma[j].value)),
          history.map((p) => (p.close > 0 ? p.close : null)),
        ],
        5,
      )}
      <div className="gl-line">
        <small>{history[0].day}</small>
        <small>{history[end].day}</small>
      </div>
    </div>
  );
}
