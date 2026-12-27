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
  const { score, trend, volume, rsi, kdj, ma } = analyze(bars);
  const signal = (label: string, value: string, n: number | null) => (
    <div className="gl-line gl-signal" key={label}>
      <strong>{label}</strong>
      <span>{value}</span>
      <b style={{ color: tone(n) }}>
        {n == null
          ? "待补齐"
          : Math.abs(n) < 1e-8
            ? "中性"
            : n > 0
              ? "看涨"
              : "看跌"}
      </b>
    </div>
  );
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
        <div className="gl-line">
          <strong>技术指标</strong>
          <small>日线 · {b?.day ?? "—"}</small>
        </div>
        {signal(
          "KDJ",
          kdj
            ? `K ${display(kdj.k)}　D ${display(kdj.d)}　J ${display(kdj.j)}`
            : "—",
          kdj ? kdj.k - kdj.d : null,
        )}
        {signal("RSI14", display(rsi), rsi == null ? null : rsi - 50)}
        {ma.map(({ n, value }) =>
          signal(
            "MA" + n,
            price(value),
            value == null ? null : b.closing - value,
          ),
        )}
        <small>
          KDJ（9,3,3）比较 K 与 D，RSI 比较
          50，均线比较收盘价与均值。相等为中性。
        </small>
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
