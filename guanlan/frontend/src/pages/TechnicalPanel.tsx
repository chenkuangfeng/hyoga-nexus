import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Empty, Input, Space, Spin, Table, Tag } from "antd";
import { request } from "../api";
import { formatPrice, formatRatioPct } from "../Market";

type Chip = {
  prices: number[];
  weights: number[];
  sample_days: number;
  average_cost: number;
  profit_ratio: number;
  cost_low: number;
  cost_high: number;
  concentration: number;
  cost_low70: number;
  cost_high70: number;
  concentration70: number;
  algorithm: string;
};
type Pattern = {
  day: string;
  code: string;
  name: string;
  english?: string;
  confirmed: boolean;
  trend?: number;
  level?: number;
  signal?: number;
};
type Period = {
  strokes?: {
    count: number;
    candidate?: {
      day: string;
      sign: number;
      price: number;
      seen: string;
    } | null;
    zone?: { low: number; high: number; confirmed: string } | null;
    recent: {
      start: string;
      end: string;
      first: number;
      last: number;
      confirmed: string;
    }[];
  };
  period: string;
  samples: number;
  day?: string;
  confirmed?: string;
  closing?: number;
  signals: {
    name: string;
    level?: number;
    first?: string;
    second?: string;
    prices?: number[];
    rsi?: number[];
  }[];
};
type Study = {
  periods: Period[];
  day: string | null;
  status: string;
  last_gap: string | null;
  calendar_missing: number;
  samples: number;
  library: string;
  pattern_count: number;
  providers: string[];
  close: number;
  standard: Record<
    string,
    {
      period: number | null;
      samples: number;
      required: number;
      buffer: number;
      values: Record<string, number>;
    }
  >;
  domestic: Record<string, number | null>;
  patterns: Pattern[];
  chips: Chip | null;
};

const value = (n: number | null) =>
  n == null ? "—" : n.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
const names: Record<string, string> = {
  SMA: "简单均线",
  EMA: "指数均线",
  RSI: "相对强弱",
  ADX: "平均趋向",
  ATR: "真实波幅均值",
  MFI: "资金流量",
  BBANDS: "布林带",
  MACD: "指数平滑异同均线",
  OBV: "能量潮",
  SAR: "抛物线转向",
  KAMA: "自适应均线",
};
const outputs: Record<string, string> = {
  macd: "DIF",
  macdsignal: "DEA",
  macdhist: "柱值",
  upperband: "上轨",
  middleband: "中轨",
  lowerband: "下轨",
};

/** 按价格从低到高绘制档位，横轴与收盘线共用价格范围，支持键盘逐档读取。 */
function ChipChart({
  compact = false,
  chip,
  close,
  currency,
}: {
  compact?: boolean;
  chip: Chip;
  close: number;
  currency: string;
}) {
  const [cursor, setCursor] = useState<number>();
  const { prices, weights } = chip;
  const max = Math.max(...weights);
  const price = (n: number) => formatPrice(n, currency);
  const i = Math.min(cursor ?? weights.indexOf(max), weights.length - 1);
  const step = 500 / prices.length;
  const x =
    prices.length === 1
      ? 250
      : step / 2 +
        ((500 - step) * (close - prices[0])) /
          (prices[prices.length - 1] - prices[0]);
  const plot = (
    <svg
      viewBox="0 0 500 160"
      style={{ width: "100%", display: "block" }}
      role="img"
      aria-label={compact ? "筹码分布预览" : "筹码价格分布，虚线表示收盘价"}
    >
      {weights.map((w, index) => (
        <g
          key={index}
          onPointerEnter={compact ? undefined : () => setCursor(index)}
        >
          <rect
            x={step * index}
            y={150 - (135 * w) / max}
            width={step * 0.94}
            height={(135 * w) / max}
            fill={
              index === i
                ? "#ce8415"
                : prices[index] < close
                  ? "#16877a"
                  : "#537aca"
            }
          />
          <rect x={step * index} width={step} height={150} fill="transparent">
            <title>
              {price(prices[index])} · {formatRatioPct(w)}
            </title>
          </rect>
        </g>
      ))}
      <line
        x1={x}
        x2={x}
        y1={0}
        y2={152}
        stroke="currentColor"
        strokeDasharray="4 3"
        strokeWidth="1.5"
        pointerEvents="none"
      />
    </svg>
  );
  if (compact)
    return (
      <span className="stock-chips">
        {plot}
        <span>
          平均成本 <b>{price(chip.average_cost)}</b> · 获利比例{" "}
          <b>{formatRatioPct(chip.profit_ratio)}</b>
        </span>
      </span>
    );
  return (
    <section style={{ minWidth: 0 }}>
      <div className="gl-line">
        <strong>筹码分布</strong>
        <small>
          {chip.sample_days} 个交易日 · {currency}
        </small>
      </div>
      <p>
        平均成本 <b>{price(chip.average_cost)}</b>　获利比例{" "}
        <b>{formatRatioPct(chip.profit_ratio)}</b>
      </p>
      {plot}
      <div className="gl-line">
        <small>{price(prices[0])}</small>
        <span>
          价格 {price(prices[i])} · 占比 {formatRatioPct(weights[i])}
        </span>
        <small>{price(prices[prices.length - 1])}</small>
      </div>
      {prices.length > 1 && (
        <input
          aria-label="查看筹码价档"
          type="range"
          style={{ width: "100%", margin: "8px 0" }}
          min={0}
          max={weights.length - 1}
          value={i}
          onChange={(e) => setCursor(Number(e.target.value))}
        />
      )}
      <div className="gl-line">
        <span>
          70% 成本区间　{price(chip.cost_low70)} – {price(chip.cost_high70)}
        </span>
        <span>集中度 {formatRatioPct(chip.concentration70)}</span>
      </div>
      <div className="gl-line">
        <span>
          90% 成本区间　{price(chip.cost_low)} – {price(chip.cost_high)}
        </span>
        <span>集中度 {formatRatioPct(chip.concentration)}</span>
      </div>
      <p>
        <small>
          虚线为收盘价，绿色为低于收盘价的估算筹码。按换手率衰减，除权可能影响结果。
          {chip.algorithm}
        </small>
      </p>
    </section>
  );
}

function useStudy(symbol: string, day: string, valid: boolean) {
  return useQuery({
    staleTime: 30000,
    queryKey: ["market", "technical-study", symbol, day],
    enabled: valid,
    queryFn: () =>
      request<Study>(
        `research/technicals/${encodeURIComponent(symbol)}?as_of=${day}`,
      ),
  });
}

/** 仅为停留的日线请求筹码。日期变化即清除旧图，不将旧分布标为新日期。 */
export function ChipPreview({
  symbol,
  day,
  currency,
}: {
  symbol: string;
  day: string | null;
  currency: string;
}) {
  const [settled, setSettled] = useState(day);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(day), 180);
    return () => window.clearTimeout(timer);
  }, [day]);
  const query = useStudy(symbol, settled ?? "", !!day && day === settled);
  if (!day) return <>暂无日线</>;
  if (day !== settled || query.isLoading) return <>读取 {day} 筹码…</>;
  const data = query.data;
  if (query.isError) return <>读取失败，打开详情重试</>;
  if (data?.day !== day || data.status !== "ok" || !data.chips)
    return <>{day} · 暂无同日筹码</>;
  return (
    <ChipChart
      key={day}
      compact
      chip={data.chips}
      close={data.close}
      currency={currency}
    />
  );
}

/** 使用服务器同日截面，所有字段共享预热与缺失边界，不从屏幕可视 K 线重新推导。 */
export function TechnicalPanel({
  chipsOnly,
  symbol,
  latest,
  currency,
}: {
  chipsOnly: boolean;
  symbol: string;
  latest: string | null;
  currency: string;
}) {
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const [day, setDay] = useState(latest ?? today);
  const valid = Boolean(day && day <= today);
  const { data, isFetching, isError } = useStudy(symbol, day, valid);
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <div className="gl-line">
        <label>
          日 K 截止日{" "}
          <Input
            type="date"
            style={{ width: 160 }}
            value={day}
            max={today}
            onChange={(e) => setDay(e.target.value)}
          />
        </label>
        {valid && data && (
          <small>
            本地不复权 · {data.day ?? "无记录"} · 连续有效 {data.samples} 日 ·{" "}
            {data.providers?.join("、")}
          </small>
        )}
      </div>
      {!valid ? (
        <Alert type="warning" message="请选择不晚于今天的截止日" />
      ) : isFetching ? (
        <Spin />
      ) : isError || !data ? (
        <Alert type="error" message="读取技术分析失败" />
      ) : data.status !== "ok" ? (
        <Empty
          description={
            data.status === "suspended"
              ? "当日停牌或零成交，指标暂停更新"
              : data.status === "gap"
                ? "开市日行情缺失，需重新预热"
                : "暂无本地日线"
          }
        />
      ) : (
        <>
          {(data.last_gap || data.calendar_missing > 0) && (
            <Alert
              type="warning"
              message={[
                data.last_gap && `${data.last_gap} 行情断档，已重新预热`,
                data.calendar_missing > 0 &&
                  `${data.calendar_missing} 根日线缺开市日历确认，连续性未完全核实`,
              ]
                .filter(Boolean)
                .join("。")}
            />
          )}
          {chipsOnly ? (
            data.chips ? (
              <ChipChart
                key={day}
                chip={data.chips}
                close={data.close}
                currency={currency}
              />
            ) : (
              <Empty description="缺少有效换手样本，无法估算筹码" />
            )
          ) : (
            <>
              <div className="gl-charts">
                <section style={{ minWidth: 0 }}>
                  <div className="gl-line">
                    <strong>国内指标</strong>
                    <small>收盘 {formatPrice(data.close, currency)}</small>
                  </div>
                  <p>
                    KDJ（9, 3, 3）　
                    {["k", "d", "j"].map((k) => (
                      <span key={k}>
                        {k.toUpperCase()} {value(data.domestic[k])}　
                      </span>
                    ))}
                  </p>
                  <Table
                    size="small"
                    rowKey="n"
                    pagination={false}
                    dataSource={[6, 12, 24].map((n) => ({
                      n,
                      rsi: data.domestic["rsi" + n],
                      bias: data.domestic["bias" + n],
                    }))}
                    columns={[
                      { title: "周期", dataIndex: "n" },
                      { title: "RSI", dataIndex: "rsi", render: value },
                      {
                        title: "BIAS",
                        dataIndex: "bias",
                        render: (n) => (n == null ? "—" : value(n) + "%"),
                      },
                    ]}
                  />
                  <p>
                    <small>
                      K、D 从 50 递推，RSI 按国内 SMA 平滑。样本不足显示 —。
                    </small>
                  </p>
                </section>
              </div>
              <strong>标准指标 · TA-Lib {data.library}</strong>
              <div className="gl-charts">
                {Object.entries(data.standard).map(([name, m]) => (
                  <div
                    key={name}
                    className="gl-line"
                    style={{
                      padding: "6px 0",
                      borderBottom: "1px solid var(--gl-border)",
                    }}
                  >
                    <span>
                      {names[name]} {name}
                      {m.period ?? ""}
                    </span>
                    <b className="gl-tabular">
                      {Object.keys(m.values).length
                        ? Object.entries(m.values)
                            .map(
                              ([k, n]) => (outputs[k] ?? "") + " " + value(n),
                            )
                            .join(" · ")
                        : `预热 ${m.samples}/${m.required}`}
                    </b>
                  </div>
                ))}
              </div>
              <small>
                不稳定指标额外预热一个周期。标准 MACD 柱值为 DIF −
                DEA，主图国内口径取两倍。
              </small>
              <strong>日周月结构确认</strong>
              <small>
                周月线跳过首个可能不完整的周期，以下一周期首个有效交易日确认。背离等待右侧两根收盘确认。
              </small>
              <Table<Period>
                size="small"
                rowKey="period"
                pagination={false}
                scroll={{ x: 650 }}
                dataSource={data.periods}
                columns={[
                  {
                    title: "周期",
                    render: (_, r) => r.period + "线 · " + r.samples + " 根",
                  },
                  { title: "末日", render: (_, r) => r.day ?? "—" },
                  { title: "确认日", render: (_, r) => r.confirmed ?? "—" },
                  {
                    title: "收盘",
                    render: (_, r) =>
                      r.closing == null
                        ? "—"
                        : formatPrice(r.closing, currency),
                  },
                  {
                    title: "本期信号",
                    render: (_, r) =>
                      r.signals.length
                        ? r.signals.map((s) => (
                            <div key={s.name}>
                              {s.name}{" "}
                              {s.level != null &&
                                formatPrice(s.level, currency)}
                              {s.first && (
                                <div>
                                  {s.first} → {s.second}
                                  <br />
                                  收盘 {s.prices?.map(value).join(" → ")}
                                  <br />
                                  RSI {s.rsi?.map(value).join(" → ")}
                                </div>
                              )}
                            </div>
                          ))
                        : r.samples
                          ? "暂无确认"
                          : "缺已确认周期",
                  },
                ]}
              />
              <strong>缠论笔结构 · 最近三笔</strong>
              <small>
                只用已确认笔计算重叠区。出现下一反向分型并满足间距后才确认前笔，末端候选仍可能变化。
              </small>
              {data.periods?.map(
                ({ period, strokes: s }) =>
                  s && (
                    <details key={period}>
                      <summary style={{ cursor: "pointer", paddingBlock: 10 }}>
                        {period}线 · 已确认 {s.count} 笔 ·{" "}
                        {s.zone
                          ? "三笔重叠 " +
                            formatPrice(s.zone.low, currency) +
                            " – " +
                            formatPrice(s.zone.high, currency) +
                            "（" +
                            s.zone.confirmed +
                            " 确认）"
                          : "暂无三笔重叠"}
                      </summary>
                      {s.recent.map((b) => (
                        <p key={b.end}>
                          {b.start} {formatPrice(b.first, currency)} → {b.end}{" "}
                          {formatPrice(b.last, currency)} · {b.confirmed} 确认
                        </p>
                      ))}
                      {s.candidate && (
                        <small>
                          候选{s.candidate.sign > 0 ? "顶" : "底"}分型 ·{" "}
                          {s.candidate.day}{" "}
                          {formatPrice(s.candidate.price, currency)} ·{" "}
                          {s.candidate.seen} 可见
                        </small>
                      )}
                    </details>
                  ),
              )}
              <strong>日 K 形态 · 最近 20 个有效日</strong>
              <small>
                扫描 {data.pattern_count} 种烛线形态。部分反转组合核验前置 5
                日反向涨跌幅是否达到 2%。结构突破以当日收盘确认。
              </small>
              <Table<Pattern>
                rowKey={(r) => r.day + r.code}
                size="small"
                dataSource={data.patterns}
                scroll={{ x: 620 }}
                pagination={{ pageSize: 8, showSizeChanger: false }}
                locale={{ emptyText: "暂无形态命中" }}
                columns={[
                  { title: "识别日", dataIndex: "day" },
                  {
                    title: "形态",
                    render: (_, r) => (
                      <>
                        {r.name} <small>{r.english ?? r.code}</small>
                      </>
                    ),
                  },
                  {
                    title: "条件",
                    render: (_, r) =>
                      r.level != null
                        ? "突破 " + formatPrice(r.level, currency)
                        : r.trend != null
                          ? "前置涨跌 " + formatRatioPct(r.trend, true)
                          : "仅形态匹配",
                  },
                  {
                    title: "状态",
                    render: (_, r) => (
                      <Tag color={r.confirmed ? "processing" : "default"}>
                        {r.confirmed
                          ? r.level != null
                            ? "突破确认"
                            : r.signal! > 0
                              ? "上行反转条件满足"
                              : "下行反转条件满足"
                          : "初筛"}
                      </Tag>
                    ),
                  },
                ]}
              />
            </>
          )}
        </>
      )}
    </Space>
  );
}
