import type { ReactNode } from "react";
import { useMemo, useState, useCallback, useRef } from "react";
import { Empty, Modal, Segmented } from "antd";
import { ProCard } from "@ant-design/pro-components";
import type { StockOverview, CollectedFact } from "../types";
import { formatPrice, formatRatioPct } from "../Market";
import { aggregate, indicators, display, intraday, numeric } from "./trend";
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
export function PriceChart({
  data,
  events = [],
  beside,
}: {
  data: StockOverview;
  events?: string[];
  beside: (day: string | null) => ReactNode;
}) {
  const [study, setStudy] = useState("全部副图");
  // 价格图纵横独立缩放，反向校正文字，避免窄屏或全屏时刻度变形。
  const axisObserver = useRef<ResizeObserver>();
  const axes = useCallback(
    (svg: SVGSVGElement | null) => {
      axisObserver.current?.disconnect();
      if (!svg) return;
      const observer = new ResizeObserver(([entry]) => {
        const { width, height } = entry.contentRect;
        if (!width || !height) return;
        const box = svg.viewBox.baseVal;
        svg.style.setProperty("--axis-x", String(box.width / width));
        svg.style.setProperty("--axis-y", String(box.height / height));
      });
      observer.observe(svg);
      axisObserver.current = observer;
    },
    [study],
  );
  const [span, zoom] = useState(90);
  const [adjust, setAdjust] = useState(false);

  const scales = data.research?.scales;
  const useScale = adjust && !!scales?.length;
  const [period, setPeriod] = useState("日K");
  const [cursor, select] = useState<number>();
  const minute = period === "分时";
  const rows = useMemo(
    () =>
      minute
        ? intraday(data.minutes ?? [])
        : aggregate(
            useScale
              ? scales!.map((factor, i) => {
                  const b = data.daily.bars[i];
                  return {
                    ...b,
                    opening: b.opening * factor,
                    closing: b.closing * factor,
                    high: b.high * factor,
                    low: b.low * factor,
                  };
                })
              : data.daily.bars,
            period,
          ),
    [data, period, minute, useScale, scales],
  );
  const points = rows.slice(minute ? 0 : -span);
  const count = points.length;
  const history = useMemo(() => indicators(rows, count), [rows, count]);
  const index = Math.min(cursor ?? count - 1, count - 1);
  const active = points[index];
  const price = (n: number | null) =>
    formatPrice(n, data.daily.summary.currency);
  const lines = minute
    ? [{ name: "分时", color: "#2982db", values: points.map((b) => b.closing) }]
    : periods.map((n, j) => ({
        name: "MA" + n,
        color: colors[j],
        values: points.map((_, i) => history[i].ma[j].value),
      }));
  const values = [
    ...points.flatMap((b) => [b.high, b.low]),
    ...lines.flatMap((l) => l.values.filter((v): v is number => v != null)),
  ];
  const high = Math.max(...values),
    low = Math.min(...values);
  const volume = Math.max(1, ...points.map((b) => b.volume ?? 0));
  const y = (n: number) =>
    high === low ? 85 : 12 + (146 * (high - n)) / (high - low);
  const dx = 620 / count,
    x = (i: number) => 64 + dx * (i + 0.5);
  const w = Math.min(18, dx * 0.67);
  // 保留最后指向的交易日，移入右栏时仍可打开同日筹码。
  const indexAt = (clientX: number, r: DOMRect) =>
    Math.max(
      0,
      Math.min(
        count - 1,
        Math.floor((((clientX - r.left) * 700) / r.width - 64) / dx),
      ),
    );
  return (
    <>
      <ProCard bordered>
        <div className="gl-line">
          <strong>行情走势</strong>
          {!minute && (
            <select
              aria-label="可视周期"
              value={span}
              onChange={(e) => {
                zoom(Number(e.target.value));
                select(undefined);
              }}
            >
              {[30, 60, 90, 180, 360].map((n) => (
                <option key={n} value={n}>
                  {n} 期
                </option>
              ))}
            </select>
          )}
          {!minute && (
            <button
              disabled={!scales?.length}
              title="按交易日链接参考价，数据不连续时截至缺口"
              onClick={() => {
                setAdjust(!adjust);
                select(undefined);
              }}
            >
              {useScale ? "前复权" : "不复权"}
            </button>
          )}
          <select
            aria-label="技术副图"
            value={study}
            onChange={(e) => setStudy(e.target.value)}
          >
            {["全部副图", "KDJ", "RSI14", "MACD"].map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
          <button
            onClick={(e) =>
              document.fullscreenElement
                ? document.exitFullscreen()
                : e.currentTarget.closest(".ant-pro-card")?.requestFullscreen()
            }
          >
            全屏
          </button>
          <span className="gl-chart-date">
            {minute && data.minutes?.[0]?.business_date} {active?.day}
          </span>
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
            <div className="gl-readings">
              {[
                ["开", price(active.opening)],
                ["高", price(active.high)],
                ["低", price(active.low)],
                ["收", price(active.closing)],
                [
                  "成交量",
                  display(active.volume) +
                    (minute && data.item.market === "HK" ? "" : " 股"),
                ],
                ["成交额", display(active.amount)],
              ].map(([key, value]) => (
                <span key={key}>
                  <small>{key}</small>
                  <b>{value}</b>
                </span>
              ))}
            </div>
            <IndicatorValues
              point={history[index]}
              currency={data.daily.summary.currency}
              period={period}
            />
            <svg
              ref={axes}
              className="gl-quotes"
              viewBox={study === "全部副图" ? "0 0 700 422" : "0 0 700 285"}
              preserveAspectRatio="none"
              role="img"
              aria-label={period + "价格与成交量，左右键查看各期，End 回到最新"}
              tabIndex={0}
              onClick={(e) =>
                select(
                  indexAt(e.clientX, e.currentTarget.getBoundingClientRect()),
                )
              }
              onKeyDown={(e) => {
                if (e.key === "End") {
                  e.preventDefault();
                  select(undefined);
                }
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
              onPointerMove={(e) =>
                select(
                  indexAt(e.clientX, e.currentTarget.getBoundingClientRect()),
                )
              }
            >
              {[0, 1, 2, 3, 4].map((i) => (
                <g key={i}>
                  <path
                    d={`M64 ${12 + i * 36.5}H684`}
                    stroke="var(--gl-border)"
                  />
                  <text
                    className="gl-axis-price"
                    x="60"
                    y={16 + i * 36.5}
                    textAnchor="end"
                  >
                    {price(high - ((high - low) * i) / 4)}
                  </text>
                </g>
              ))}
              <text y="188">成交量</text>
              <text y="207" className="gl-volume-axis">
                {points.some((b) => b.volume != null)
                  ? display(volume)
                  : "暂无"}
              </text>
              {points.map((b, i) => {
                const color = tone(
                  b.closing - (minute && i ? points[i - 1].closing : b.opening),
                );
                const v = ((b.volume ?? 0) * 39) / volume;
                return (
                  <g key={i} fill={color}>
                    {period === "日K" && events.includes(b.day) && (
                      <circle cx={x(i)} cy={167} r={3} fill="#e99b24">
                        <title>{b.day} 龙虎榜披露</title>
                      </circle>
                    )}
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
                      y={211 - v}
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
                        className={
                          i === count - 1 ||
                          (i % (2 * Math.ceil(count / 5)) === 0 &&
                            i < count * 0.72)
                            ? undefined
                            : "gl-minor-tick"
                        }
                        y={study === "全部副图" ? 418 : 282}
                      >
                        {minute ? b.day : b.day.slice(2)}
                      </text>
                    )}
                  </g>
                );
              })}
              <StudyPlots
                study={study}
                history={history}
                x={x}
                width={w}
                index={index}
              />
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
                d={`M${x(index)} 5V399`}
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
                  " 期 · " +
                  (useScale ? "参考价前复权" : "不复权") +
                  " · 均线按所选周期计算" +
                  (period === "日K" ? "" : " · 首尾周期可能不完整")}
            </small>
          </>
        )}
      </ProCard>
      {beside(minute ? data.daily.summary.latest_day : (active?.day ?? null))}
    </>
  );
}

/** 价格、估值和技术信号各自标注数据时点。 */
export function QuoteSummary({
  data,
  children,
}: {
  data: StockOverview;
  children: ReactNode;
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
  // 详情对比快照与日线日期，跨日时不混用上一交易日的量价。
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
        volume: numeric(snap.cum_volume),
        amount: numeric(snap.cum_amount),
      }
    : b;
  const prev = snap
    ? numeric(snap.prev_close)
    : (b?.previous_close ?? s.prev_close);
  const diff =
    quote?.change ??
    (quote?.closing != null && prev ? quote.closing - prev : null);
  const pct = quote?.change_pct ?? (diff != null && prev ? diff / prev : null);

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
        <StockHeat data={data} />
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
          {"　"}近90期高低 {price(s.high_90)} / {price(s.low_90)}
        </small>
      </ProCard>
      {children}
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
  compactDate,
}: {
  rows: CollectedFact[];
  field: string;
  title: string;
  ratio?: boolean;
  period?: string;
  compactDate?: boolean;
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
                  : compactDate
                    ? date.slice(5)
                    : date}
            </small>
          </div>
        ))}
      </div>
    </div>
  );
}

type History = ReturnType<typeof indicators>;
type Series = (number | null)[];

/** 所有副图直接使用主图的横坐标与游标，仅按指标独立映射纵轴。 */
function StudyPlots({
  study,
  history,
  x,
  width,
  index,
}: {
  study: string;
  history: History;
  x: (i: number) => number;
  width: number;
  index: number;
}) {
  function plot(
    name: string,
    top: number,
    series: Series[],
    levels: number[],
    needed: number,
    bars?: Series,
  ) {
    const values = [...series.flat(), ...(bars ?? [])].filter(
      (v): v is number => v != null,
    );
    const high = Math.max(...values, ...levels),
      low = Math.min(...values, ...levels);
    const y = (v: number) =>
      top + 6 + (high === low ? 24 : (48 * (high - v)) / (high - low));
    return (
      <g role="img" aria-label={name + "走势"}>
        <path d={`M0 ${top}H684`} stroke="var(--gl-border)" />
        <text y={top + 34}>{name}</text>
        {!values.length ? (
          <text x="300" y={top + 34}>
            需 {needed} 期数据
          </text>
        ) : (
          <>
            {levels.map((v) => (
              <path
                key={v}
                stroke="currentColor"
                strokeOpacity=".22"
                strokeDasharray={v === 0 ? "" : "4 4"}
                d={`M64 ${y(v)}H684`}
              />
            ))}
            {bars?.map((v, i) =>
              v == null ? null : (
                <rect
                  key={i}
                  x={x(i) - width / 2}
                  width={width}
                  y={Math.min(y(v), y(0))}
                  height={Math.abs(y(v) - y(0))}
                  fill={tone(v)}
                  opacity=".75"
                />
              ),
            )}
            {series.map((line, j) => {
              const color = series.length === 1 ? colors[2] : colors[j];
              const selected = line[index];
              return (
                <g key={j}>
                  <path
                    d={line
                      .map((v, i) =>
                        v == null
                          ? ""
                          : `${line[i - 1] == null ? "M" : "L"}${x(i)} ${y(v)}`,
                      )
                      .join(" ")}
                    fill="none"
                    stroke={color}
                    strokeWidth="1.5"
                    vectorEffect="non-scaling-stroke"
                  />
                  {selected != null && (
                    <circle
                      cx={x(index)}
                      cy={y(selected)}
                      r="2.6"
                      fill={color}
                    />
                  )}
                </g>
              );
            })}
          </>
        )}
      </g>
    );
  }
  return (
    <>
      {(study === "全部副图" || study === "KDJ") &&
        plot(
          "KDJ",
          216,
          (["k", "d", "j"] as const).map((k) =>
            history.map((p) => p.kdj?.[k] ?? null),
          ),
          [20, 80],
          9,
        )}
      {(study === "全部副图" || study === "RSI14") &&
        plot(
          "RSI14",
          study === "全部副图" ? 277 : 216,
          [history.map((p) => p.rsi)],
          [0, 30, 50, 70, 100],
          15,
        )}
      {(study === "全部副图" || study === "MACD") &&
        plot(
          "MACD",
          study === "全部副图" ? 338 : 216,
          (["dif", "dea"] as const).map((k) =>
            history.map((p) => p.macd?.[k] ?? null),
          ),
          [0],
          34,
          history.map((p) => p.macd?.bar ?? null),
        )}
    </>
  );
}

/** 量价区逐项对照当前周期，数值颜色与图表线条对应，方向另以文字标明。 */
function IndicatorValues({
  point,
  currency,
  period,
}: {
  point?: History[number];
  currency: string;
  period: string;
}) {
  if (!point) return <Empty description="暂无对应周期指标" />;
  const { kdj, rsi, ma, macd } = point;
  const signal = (value: number | null) => (
    <b style={{ color: tone(value) }}>
      {value == null
        ? "—"
        : Math.abs(value) < 1e-8
          ? "中性"
          : value > 0
            ? "看涨"
            : "看跌"}
    </b>
  );
  function row(
    label: string,
    values: [string, number | undefined][],
    direction: number | null,
    rule: string,
  ) {
    return (
      <div className="gl-study-row" title={rule}>
        <div className="gl-line">
          <strong>{label}</strong>
          {signal(direction)}
        </div>
        <div className="gl-study-numbers">
          {values.map(([key, value], j) => (
            <span key={key}>
              <b
                style={{
                  color:
                    label === "RSI14"
                      ? colors[2]
                      : key === "柱"
                        ? tone(value ?? null)
                        : colors[j],
                }}
              >
                {key}
              </b>{" "}
              {display(value)}
            </span>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="gl-indicators">
      <div className="gl-study-period">
        <strong>技术指标</strong>
        <small>
          {period} · {point.day}
        </small>
      </div>
      {row(
        "KDJ",
        [
          ["K", kdj?.k],
          ["D", kdj?.d],
          ["J", kdj?.j],
        ],
        kdj ? kdj.k - kdj.d : null,
        "K 与 D 比较",
      )}
      {row(
        "RSI14",
        [["", rsi ?? undefined]],
        rsi == null ? null : rsi - 50,
        "RSI 与 50 比较",
      )}
      {row(
        "MACD",
        [
          ["DIF", macd?.dif],
          ["DEA", macd?.dea],
          ["柱", macd?.bar],
        ],
        macd?.bar ?? null,
        "柱值为 DIF 与 DEA 差值的两倍",
      )}
      <div className="gl-ma-strip">
        {ma.map(({ n, value }, j) => (
          <div className="gl-ma-value" key={n}>
            <b style={{ color: colors[j] }}>MA{n}</b>
            <span>{formatPrice(value, currency)}</span>
            {signal(value == null ? null : point.close - value)}
          </div>
        ))}
      </div>
    </div>
  );
}

/** 基本信息只占一行，展开核对人气榜与概念涨幅榜各自的观测日期。 */
function StockHeat({ data }: { data: StockOverview }) {
  const [open, setOpen] = useState(false);
  const { item, heat } = data;
  const hk = item.market === "HK";
  const popularity = heat?.popularity;
  const concepts = heat?.concepts ?? [];
  const position =
    popularity?.rank != null
      ? `第 ${popularity.rank} 名`
      : popularity?.day
        ? "未上榜"
        : "暂无数据";
  const summary = concepts
    .slice(0, 3)
    .map((c) => c.name + (c.rank == null ? "" : " #" + c.rank))
    .join("　");
  return (
    <>
      <button
        type="button"
        className="gl-heat"
        onClick={() => setOpen(true)}
        aria-label="查看个股人气与概念涨幅排行"
      >
        <span>
          个股人气 <b>{position}</b>
        </span>
        {!hk && (
          <span className="gl-heat-names">
            所属概念　{summary || "暂无本地记录"}
          </span>
        )}
        <b>
          {!hk && concepts.length > 3
            ? `全部 ${concepts.length} 个`
            : "热度排行"}{" "}
          ›
        </b>
      </button>
      <Modal
        open={open}
        onCancel={() => setOpen(false)}
        footer={null}
        title={item.name + " · 热度排行"}
        width={540}
      >
        <div className="gl-line">
          <strong>
            {hk ? "港股人气榜" : "A 股人气榜"} · {position}
          </strong>
          <small>{popularity?.day ?? "暂无榜单日期"}</small>
        </div>
        <p>
          东方财富人气榜前 100 名，按本地最新榜单匹配。
          {!popularity?.day &&
            "请在「实时与盘中」同步" + (hk ? "港股人气榜" : "热榜") + "。"}
        </p>
        {hk ? (
          <p>港股暂未接入所属概念数据。</p>
        ) : (
          <>
            <div className="gl-line">
              <strong>所属概念 · 涨幅排行</strong>
              <small>{heat?.theme_day ?? "暂无同花顺概念快照"}</small>
            </div>
            <p>
              排名取自同花顺概念快照，仅展示已采集的概念成员。
              {!heat?.theme_day &&
                "请在「资金流向与市场情绪」同步同花顺概念快照。"}
            </p>
            {concepts.length ? (
              <table className="gl-heat-list">
                <thead>
                  <tr>
                    <th>概念</th>
                    <th>排名</th>
                    <th>涨跌幅</th>
                    <th>成分日期</th>
                  </tr>
                </thead>
                <tbody>
                  {concepts.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      <td>{c.rank ?? "—"}</td>
                      <td style={{ color: tone(c.change_ratio) }}>
                        {formatRatioPct(c.change_ratio, true)}
                      </td>
                      <td>{c.member_day}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="本地最新概念成员中未匹配到该股"
              />
            )}
          </>
        )}
      </Modal>
    </>
  );
}
