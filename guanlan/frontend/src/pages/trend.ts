import type { Bar, CollectedFact } from "../types";

/** 按日期倒序输入本地收盘价。固定窗口内缺值时拒绝跨缺口拼接。 */
export function measureTrend(closes: number[]) {
  const prices = closes.slice(0, 21).reverse();
  if (prices.length < 21 || prices.some((p) => !Number.isFinite(p) || p <= 0))
    return null;
  let peak = prices[0],
    drawdown = 0,
    distance = 0,
    rises = 0,
    falls = 0;
  for (let i = 1; i < prices.length; i++) {
    const delta = prices[i] - prices[i - 1];
    distance += Math.abs(delta);
    if (delta > 0) rises++;
    if (delta < 0) falls++;
    // 仅与此前峰值比较，避免把先低后高误判为回撤。
    peak = Math.max(peak, prices[i]);
    drawdown = Math.max(drawdown, (peak - prices[i]) / peak);
  }
  const net = prices[20] - prices[0];
  return {
    score: distance ? Math.round(50 + (50 * net) / distance) : 50,
    change: net / prices[0],
    drawdown,
    rises,
    falls,
  };
}

export type Candle = Pick<
  Bar,
  "day" | "opening" | "high" | "low" | "closing" | "volume" | "amount"
>;
export function numeric(v: unknown) {
  if (typeof v !== "number" && (typeof v !== "string" || !v.trim()))
    return null;
  return Number.isFinite(Number(v)) ? Number(v) : null;
}
export function display(v: unknown) {
  const n = numeric(v);
  if (n == null) return "—";
  const scale = Math.abs(n) >= 1e8 ? 1e8 : Math.abs(n) >= 1e4 ? 1e4 : 1;
  return (
    (n / scale).toFixed(2) + (scale === 1 ? "" : scale === 1e4 ? "万" : "亿")
  );
}

/** 倒序日线按自然周（周一开始）或自然月合并，返回正序。缺失的量、额分别保留为空。 */
export function aggregate(bars: Candle[], period: string) {
  const result: Candle[] = [];
  let last = "";
  for (const b of [...bars].reverse()) {
    const date = new Date(b.day);
    date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
    const key =
      period === "周K"
        ? date.toISOString().slice(0, 10)
        : period === "月K"
          ? b.day.slice(0, 7)
          : b.day;
    if (key !== last) {
      result.push({ ...b });
      last = key;
      continue;
    }
    const row = result[result.length - 1];
    row.day = b.day;
    row.closing = b.closing;
    row.high = Math.max(row.high, b.high);
    row.low = Math.min(row.low, b.low);
    row.amount =
      row.amount == null || b.amount == null ? null : row.amount + b.amount;
    row.volume =
      row.volume == null || b.volume == null ? null : row.volume + b.volume;
  }
  return result;
}

/** 分时只展示实采时点，统一到交易所时区，不以日线插值。 */
export function intraday(rows: CollectedFact[]): Candle[] {
  const points = new Map<string, Candle>();
  const clock = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  for (const { body } of rows) {
    const stamp = String(body.end_at ?? body.record_id);
    const day =
      /(?:Z|[+-]\d\d:\d\d)$/.test(stamp) && Number.isFinite(Date.parse(stamp))
        ? clock.format(new Date(stamp))
        : stamp.match(/\d\d:\d\d/)?.[0];
    const closing = numeric(body.close ?? body.closing);
    if (!day || !closing || closing < 0 || points.has(day)) continue;
    points.set(day, {
      day,
      closing,
      opening: numeric(body.open ?? body.opening) ?? closing,
      high: numeric(body.high) ?? closing,
      low: numeric(body.low) ?? closing,
      amount: numeric(body.amount),
      volume: numeric(body.volume),
    });
  }
  return [...points.values()].sort((a, b) => a.day.localeCompare(b.day));
}

export function average(rows: Candle[], i: number, n: number) {
  if (i + 1 < n) return null;
  return rows.slice(i + 1 - n, i + 1).reduce((a, b) => a + b.closing, 0) / n;
}

/** 正序输入，先对完整历史递推，再保留可见部分。MACD 采用首价初始化的 EMA12、26 及信号线 EMA9。 */
export function indicators(rows: Candle[], limit: number) {
  let fast = 0,
    slow = 0,
    dif = 0,
    dea = 0;
  let gain = 0,
    loss = 0,
    k = 50,
    d = 50,
    valid = 0,
    ranges = 0;
  // 用完整历史预热递推指标，截取窗口只影响绘图。
  const read = (i: number) => ({
    day: rows[i].day,
    close: rows[i].closing,
    rsi: valid < 15 ? null : gain + loss ? (100 * gain) / (gain + loss) : 50,
    macd: valid >= 34 ? { dif, dea, bar: 2 * (dif - dea) } : null,
    kdj: ranges >= 9 ? { k, d, j: 3 * k - 2 * d } : null,
    ma: [5, 10, 20, 60].map((n) => ({
      n,
      value: valid >= n ? average(rows, i, n) : null,
    })),
  });
  const history: ReturnType<typeof read>[] = [];
  function advance(b: Candle, i: number) {
    if (!Number.isFinite(b.closing) || b.closing <= 0) {
      valid = ranges = gain = loss = 0;
      k = d = 50;
      return;
    }
    valid++;
    fast = valid === 1 ? b.closing : fast + (2 * (b.closing - fast)) / 13;
    slow = valid === 1 ? b.closing : slow + (2 * (b.closing - slow)) / 27;
    dif = fast - slow;
    dea = valid === 1 ? 0 : dea + (dif - dea) / 5;
    if (valid > 1) {
      const delta = b.closing - rows[i - 1].closing;
      gain = (valid > 15 ? (gain * 13) / 14 : gain) + Math.max(delta, 0) / 14;
      loss = (valid > 15 ? (loss * 13) / 14 : loss) + Math.max(-delta, 0) / 14;
    }
    if (!(b.low > 0 && b.high >= b.closing && b.low <= b.closing)) {
      ranges = 0;
      k = d = 50;
      return;
    }
    if (++ranges >= 9) {
      const window = rows.slice(i - 8, i + 1);
      const high = Math.max(...window.map((r) => r.high)),
        low = Math.min(...window.map((r) => r.low));
      k =
        (2 * k +
          (high === low ? 50 : (100 * (b.closing - low)) / (high - low))) /
        3;
      d = (2 * d + k) / 3;
    }
  }
  rows.forEach((b, i) => {
    advance(b, i);
    if (i >= rows.length - limit) history.push(read(i));
  });
  return history;
}

/** 评分固定使用倒序日线，图表切换周期不改变评分。 */
export function analyze(bars: Bar[]) {
  const trend = measureTrend(bars.map((b) => b.closing));
  const history = indicators([...bars].reverse(), 60);
  const latest = history.at(-1);
  const rsi = latest?.rsi ?? null;
  let total = 0,
    bull = 0;
  if (trend)
    for (let i = 0; i < 20; i++) {
      const v = bars[i].volume;
      if (v == null || !Number.isFinite(v) || v < 0) {
        total = 0;
        break;
      }
      total += v;
      bull += (v * (1 + Math.sign(bars[i].closing - bars[i + 1].closing))) / 2;
    }
  const volume = total ? (bull / total) * 100 : null;
  const score =
    trend && volume != null && rsi != null
      ? Math.round(0.4 * trend.score + 0.3 * rsi + 0.3 * volume)
      : null;
  return {
    trend,
    rsi,
    volume,
    score,
    history,
    kdj: latest?.kdj ?? null,
    ma: latest?.ma ?? [],
  };
}
